"""Aggregate evidence for accounts created this period, without account details."""
from collections import Counter
from sqlalchemy import text

# Labels in display order. Each account without a recorded action belongs to one row.
REASONS = {
    'question': 'Сервер выдал вопрос, ответа пока нет',
    'page': 'Открыли анкету, выдача вопроса не записана',
    'tried': 'Уже пробовали решать задачи дня',
    'login': 'Есть вход, дальнейших шагов не видно',
    'rejected': 'Вводили код, проверка не прошла',
    'failed': 'Ошибка отправки, успешной отправки не видно',
    'accepted_view': 'Письмо принято сервисом, форму ввода кода запросили, попытка входа не записана',
    'accepted': 'Письмо принято сервисом, запроса формы ввода кода не видно',
    'requested': 'Есть запрос кода, результат отправки неизвестен',
    'pending': 'Осталась отметка о незавершённой регистрации по почте',
    'unknown': 'Недостаточно данных о входе',
    'adult': 'Роль учителя или родителя',
    'excluded': 'Гостевые, служебные или с неизвестной ролью',
}


def _daily_sql(has):
    # Keep a missing ledger distinct from an observed zero. Follow the same
    # paper exclusion and retry rules as the admin daily task report.
    if not (has('daily_task_sets', 'id', 'user_id') and
            has('daily_task_items', 'daily_set_id', 'answered_at', 'is_correct') and
            has('bank_issues', 'user_id', 'subtopic', 'answered_at', 'is_correct')):
        return None
    retry = ''
    if has('logic_retries', 'item_id', 'attempted_at') and has('daily_task_items', 'id'):
        retry = """
            UNION ALL
            SELECT d.user_id, r.attempted_at, FALSE
            FROM daily_task_sets d JOIN daily_task_items i ON d.id = i.daily_set_id
            JOIN logic_retries r ON r.item_id = i.id
            WHERE r.attempted_at >= :start AND r.attempted_at < :cutoff
        """
    return """
        SELECT d.user_id, i.answered_at AS stamp, i.is_correct AS correct
        FROM daily_task_sets d JOIN daily_task_items i ON d.id = i.daily_set_id
        WHERE i.answered_at >= :start AND i.answered_at < :cutoff AND i.is_correct IS NOT NULL
        UNION ALL
        SELECT user_id, answered_at, is_correct FROM bank_issues
        WHERE answered_at >= :start AND answered_at < :cutoff AND is_correct IS NOT NULL
          AND COALESCE(subtopic,'') NOT LIKE :paper
    """ + retry


def _reason(row):
    if row['excluded']:
        return 'excluded'
    if row['adult']:
        return 'adult'
    if row['tried']:
        return 'tried'
    if row['question']:
        return 'question'
    if row['page']:
        return 'page'
    if row['login']:
        return 'login'
    if row['rejected']:
        return 'rejected'
    if row['accepted']:
        return 'accepted_view' if row['code_form'] else 'accepted'
    if row['failed']:
        return 'failed'
    if row['requested']:
        return 'requested'
    if row['pending']:
        return 'pending'
    return 'unknown'


def entry_report(conn, schema, start, cutoff):
    """Same creation window as journey, but freeze events at the period boundary."""
    tables = set(schema.get_table_names())
    columns = {}

    def has(table, *keys):
        if table not in tables:
            return False
        if table not in columns:
            columns[table] = {c['name'] for c in schema.get_columns(table)}
        return set(keys) <= columns[table]

    if not has('users', 'created_at', 'last_login', 'role', 'is_guest', 'id'):
        return None
    # The old SQLite default timestamp omitted fractions for signup and survey steps.
    lower = 'e.created_at >= a.created_at'
    if conn.dialect.name == 'sqlite':
        lower += ' OR (length(e.created_at)=19 AND e.created_at=substr(a.created_at,1,19))'
        track = "CASE WHEN json_valid(e.props) THEN json_extract(e.props, '$.track') END"
    else:
        track = "CAST(e.props AS jsonb)->>'track'"
    # A GET of /verify-code can also be the delivery-error page. Only count
    # requests following acceptance, including resends of a still valid code.
    # Keep session markers internal to SQL. Older snapshots may lack them.
    session_partition = ', e.anon_id' if has('funnel_events', 'anon_id') else ''
    evidence = [f"""
        SELECT e.user_id, CASE WHEN e.event='intake_finish_v1' THEN
                 CASE WHEN ({track})='role' THEN 'role_selected' ELSE 'intake_done' END
                 WHEN e.event='login_code_view_v1' AND (
                     LAG(e.event) OVER history='login_code_accepted_v1'
                     OR (LAG(e.event) OVER history='login_code_cooldown_v1' AND
                         MAX(CASE WHEN e.event='login_code_accepted_v1' THEN 1 ELSE 0 END) OVER history=1)
                 ) THEN 'code_form'
                 ELSE e.event END AS kind
        FROM funnel_events e JOIN accounts a ON a.id=e.user_id
        WHERE ({lower}) AND e.created_at < :cutoff AND e.event IN (
            'signup','login_code_success_v1','intake_answer','intake_done','intake_skip','intake_step_v1',
            'intake_finish_v1','intake_anchor_answer_v1','intake_anchor_skip_v1',
            'login_code_rejected_v1','login_code_failed_v1','login_code_unavailable_v1',
            'login_code_accepted_v1','login_code_request_v1','login_code_browser_v1',
            'login_code_view_v1','login_code_cooldown_v1','first_task_solved')
        WINDOW history AS (PARTITION BY e.user_id{session_partition} ORDER BY e.created_at, e.id
                           ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
    """]
    if has('page_views', 'user_id', 'created_at', 'path'):
        evidence.append("""
            SELECT p.user_id, 'page' FROM page_views p JOIN accounts a ON a.id=p.user_id
            WHERE p.created_at >= a.created_at AND p.created_at < :cutoff AND p.path='/intake'
        """)
    if has('funnel_email_registrations', 'user_id', 'user_created_at'):
        evidence.append("""
            SELECT m.user_id, 'pending' FROM funnel_email_registrations m JOIN accounts a
              ON a.id=m.user_id AND a.created_at=m.user_created_at
        """)
    daily = _daily_sql(has)
    params = {'start': start, 'cutoff': cutoff}
    if daily:
        from services.probnik_daily import PROBNIK_BANK_PREFIX
        params['paper'] = PROBNIK_BANK_PREFIX + '%'
        evidence.append(f"""
            SELECT t.user_id, CASE WHEN t.correct THEN 'solved' ELSE 'attempt' END
            FROM ({daily}) t JOIN accounts a ON a.id=t.user_id WHERE t.stamp >= a.created_at
        """)

    # The query exposes only group sizes and boolean flags. Never select emails,
    # nicknames, answer payloads, anonymous visitor keys or individual identifiers.
    query = text(f"""
        WITH accounts AS (
            SELECT id, created_at,
                   CASE WHEN last_login >= created_at AND last_login < :cutoff THEN 1 ELSE 0 END AS signed_in,
                   CASE WHEN id=1 OR is_guest IS NOT FALSE OR role IS NULL
                             OR role NOT IN ('student','teacher','parent') THEN 1 ELSE 0 END AS excluded,
                   CASE WHEN role IN ('teacher','parent') THEN 1 ELSE 0 END AS adult
            FROM users WHERE created_at >= :start AND created_at < :cutoff
        ), evidence AS (
            {' UNION ALL '.join(evidence)}
        ), flags AS (
            SELECT a.excluded, MAX(CASE WHEN kind='role_selected' THEN 1 ELSE a.adult END) AS adult,
                MAX(CASE WHEN kind IN ('intake_answer','intake_skip','intake_done',
                    'intake_anchor_answer_v1','intake_anchor_skip_v1') THEN 1 ELSE 0 END) AS acted,
                MAX(CASE WHEN kind='intake_done' THEN 1 ELSE 0 END) AS finished,
                MAX(CASE WHEN kind='intake_step_v1' THEN 1 ELSE 0 END) AS question,
                MAX(CASE WHEN kind='page' THEN 1 ELSE 0 END) AS page,
                MAX(CASE WHEN kind IN ('signup','login_code_success_v1') THEN 1 ELSE a.signed_in END) AS login,
                MAX(CASE WHEN kind='login_code_rejected_v1' THEN 1 ELSE 0 END) AS rejected,
                MAX(CASE WHEN kind IN ('login_code_unavailable_v1','login_code_failed_v1') THEN 1 ELSE 0 END) AS failed,
                MAX(CASE WHEN kind='login_code_accepted_v1' THEN 1 ELSE 0 END) AS accepted,
                MAX(CASE WHEN kind='login_code_success_v1' THEN 1 ELSE 0 END) AS code_success,
                MAX(CASE WHEN kind='code_form' THEN 1 ELSE 0 END) AS code_form,
                MAX(CASE WHEN kind='login_code_request_v1' THEN 1 ELSE 0 END) AS requested,
                MAX(CASE WHEN kind='login_code_browser_v1' THEN 1 ELSE 0 END) AS browser,
                MAX(CASE WHEN kind='pending' THEN 1 ELSE 0 END) AS pending,
                MAX(CASE WHEN kind IN ('attempt','solved') THEN 1 ELSE 0 END) AS tried,
                MAX(CASE WHEN kind='solved' THEN 1 ELSE 0 END) AS solved,
                MAX(CASE WHEN kind='first_task_solved' THEN 1 ELSE 0 END) AS tracked
            FROM accounts a LEFT JOIN evidence e ON e.user_id=a.id
            GROUP BY a.id,a.excluded,a.adult
        )
        SELECT *, COUNT(*) AS n FROM flags
        GROUP BY excluded,adult,acted,finished,question,page,login,rejected,failed,accepted,
                 code_form,code_success,requested,browser,pending,tried,solved,tracked
    """)
    totals, reasons = Counter(), Counter()
    for row in conn.execute(query, params).mappings():
        n = row['n']
        totals['accounts'] += n
        if not row['acted']:
            reasons[_reason(row)] += n
        if row['excluded'] or row['adult']:
            continue
        totals['students'] += n
        for key in ('login', 'acted', 'finished', 'tried', 'solved', 'requested'):
            totals[key] += n * row[key]
        if row['requested']:
            for key in ('accepted', 'code_form', 'code_success', 'browser'):
                totals[key] += n * row[key]
            if row['browser'] and row['code_success']:
                totals['browser_success'] += n
        if row['solved'] and not row['tracked']:
            totals['untracked'] += n
    return {
        **{key: totals[key] for key in ('accounts','students','login','acted','finished')},
        'without_action': sum(reasons.values()),
        'groups': [{'key': k, 'label': label, 'n': reasons[k]} for k, label in REASONS.items() if reasons[k]],
        'mail': {k: totals[k] for k in ('requested', 'accepted', 'code_form', 'code_success',
                                        'browser', 'browser_success')},
        'tasks': {key: totals[key] for key in ('tried', 'solved', 'untracked')} if daily else None,
    }
