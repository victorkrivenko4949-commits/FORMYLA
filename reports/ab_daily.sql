-- Ежедневный отчёт по эксперименту, PostgreSQL, только чтение.
-- :experiment_id — идентификатор эксперимента. Одна строка на группу и дату
-- назначения по Москве. Для ретроспективного среза вместо statement_timestamp()
-- укажите TIMESTAMPTZ с явным смещением. SQL соответствует routes/ab.py.
-- Абсолютный DAU всех пользователей рассчитывает services/launch_metrics.py.
WITH report_clock AS (
    SELECT statement_timestamp() AT TIME ZONE 'UTC' AS as_of_utc,
           (statement_timestamp() AT TIME ZONE 'Europe/Moscow')::date AS today_msk
),
assigned AS (
    SELECT user_id, cohort, assigned_at,
           (assigned_at AT TIME ZONE 'UTC' AT TIME ZONE 'Europe/Moscow')::date AS assigned_msk
    FROM ab_cohort
    WHERE experiment_id = :experiment_id
),
answers AS (
    SELECT s.user_id, i.answered_at
    FROM daily_task_items i JOIN daily_task_sets s ON s.id = i.daily_set_id
    WHERE i.user_answer IS NOT NULL AND i.answered_at IS NOT NULL
    UNION ALL
    SELECT b.user_id, b.answered_at
    FROM bank_issues b
    WHERE b.user_answer IS NOT NULL AND b.answered_at IS NOT NULL
),
answer_days AS (
    SELECT a.user_id, a.assigned_msk,
           (r.answered_at AT TIME ZONE 'UTC' AT TIME ZONE 'Europe/Moscow')::date AS answer_msk
    FROM answers r JOIN assigned a ON a.user_id = r.user_id
    CROSS JOIN report_clock c
    WHERE r.answered_at >= a.assigned_at AND r.answered_at < c.as_of_utc
),
-- В Python существующее окно active_7d включает даты D0…D7.
-- Сначала одна строка на участника, чтобы число дней и задач не меняло знаменатель.
activity AS (
    SELECT user_id, COUNT(*) AS tasks,
           MAX(CASE WHEN answer_msk = assigned_msk + 7 THEN 1 ELSE 0 END) AS answered_d7
    FROM answer_days
    WHERE answer_msk BETWEEN assigned_msk AND assigned_msk + 7
    GROUP BY user_id
),
paid AS (
    SELECT DISTINCT a.user_id
    FROM orders o JOIN assigned a ON a.user_id = o.beneficiary_user_id
    CROSS JOIN report_clock c
    WHERE o.status = 'paid' AND COALESCE(CAST(o.is_test AS INTEGER), 0) = 0
      AND o.paid_at >= a.assigned_at AND o.paid_at < c.as_of_utc
)
SELECT a.cohort, a.assigned_msk,
       COUNT(*) AS assigned_n,
       COUNT(u.user_id) AS active_7d,
       COALESCE(SUM(u.tasks), 0) AS tasks_total_7d,
       COUNT(p.user_id) AS paid_after_assignment,
       CASE WHEN a.assigned_msk + 7 < c.today_msk
            THEN COUNT(*) FILTER (WHERE u.answered_d7 = 1) END AS d7_retained,
       COUNT(*) FILTER (WHERE a.assigned_msk + 7 < c.today_msk) AS d7_eligible
FROM assigned a
CROSS JOIN report_clock c
LEFT JOIN activity u ON u.user_id = a.user_id
LEFT JOIN paid p ON p.user_id = a.user_id
GROUP BY a.cohort, a.assigned_msk, c.today_msk
ORDER BY a.cohort, a.assigned_msk;
