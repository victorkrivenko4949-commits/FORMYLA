# -*- coding: utf-8 -*-
"""Модели раздела «Задачи дня» (Daily Tasks).

3 нормализованные таблицы:

1. daily_task_sets       — один сет на пользователя на день
2. daily_task_items      — 10 задач внутри сета (position 1-10)
3. daily_generation_jobs — фоновый джоб генерации (один на пользователя на день)
"""

from datetime import datetime

from sqlalchemy import event
from sqlalchemy.orm import validates
from sqlalchemy.orm.attributes import set_committed_value

from models import db
from daily_tasks.math_normalize import normalize_hints_json, normalize_math_full


class DailyTaskSet(db.Model):
    """Один набор «Задачи дня» для пользователя на конкретную дату.

    TZ Sec 3 (document lines 144–164).
    """

    __tablename__ = 'daily_task_sets'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    target_date = db.Column(db.Date, nullable=False, index=True)
    class_level = db.Column(db.Integer, nullable=True)
    status = db.Column(db.String(32), nullable=False, default='pending')
    # status values: pending, generating, ready, failed, expired
    generated_at = db.Column(db.DateTime, nullable=True)
    triggered_by = db.Column(db.String(64), nullable=True)
    # triggered_by: 'adaptive_test', 'manual', 'cron'
    reason_summary = db.Column(db.Text, nullable=True)
    pipeline_log = db.Column(db.Text, nullable=True)
    total_cost_usd = db.Column(db.Float, nullable=False, default=0.0)
    # OLYMPIAD_DAILY_V1: контекст выдачи (JSON: olympiad_slug, grade,
    # profile_version) — сверяется при повторном чтении: смена олимпиады/
    # класса/профиля не отдаёт ученику несовместимый сет.
    olympiad_context = db.Column(db.Text, nullable=True)

    # --- relationships ---
    user = db.relationship('User', backref=db.backref('daily_task_sets', lazy='dynamic'))
    items = db.relationship(
        'DailyTaskItem',
        back_populates='daily_set',
        lazy='dynamic',
        cascade='all, delete-orphan',
        order_by='DailyTaskItem.position',
    )

    __table_args__ = (
        db.UniqueConstraint('user_id', 'target_date', name='_daily_set_user_date_uc'),
    )

    def __repr__(self):
        return (
            f'<DailyTaskSet #{self.id} user={self.user_id} '
            f'date={self.target_date} status={self.status!r}>'
        )


class DailyTaskItem(db.Model):
    """Одна задача внутри сета «Задачи дня».

    TZ Sec 3 (document lines 165–207).
    """

    __tablename__ = 'daily_task_items'

    id = db.Column(db.Integer, primary_key=True)
    daily_set_id = db.Column(
        db.Integer,
        db.ForeignKey('daily_task_sets.id', ondelete='CASCADE'),
        nullable=False,
        index=True,
    )
    position = db.Column(db.Integer, nullable=False)  # 1..10

    # --- мета-поля (заполняются на шаге Gemini) ---
    slot_kind = db.Column(db.String(32), nullable=True)
    # slot_kind: 'weakness', 'review', 'new_topic', 'mixed',
    #            'weak_base', 'weak_main', 'weak_challenge',
    #            'strong_review', 'strong_challenge', 'calibration'
    subject = db.Column(db.String(100), nullable=True)
    topic = db.Column(db.String(200), nullable=True)
    subtopic = db.Column(db.String(100), nullable=True)
    difficulty_level = db.Column(db.Integer, nullable=True)  # 1..8
    weakness_score = db.Column(db.Float, nullable=True)
    reason = db.Column(db.Text, nullable=True)

    # PR percent_to_level + calibration (2026-06-08):
    # True если задача даётся по теме БЕЗ пройденного диагностического
    # теста (т.е. это калибровочная задача). UI рисует бейдж «калибровка».
    is_calibration = db.Column(db.Boolean, nullable=False, default=False)

    # --- контент (заполняется на шаге Opus) ---
    task_text = db.Column(db.Text, nullable=False)
    correct_answer = db.Column(db.Text, nullable=True)
    solution = db.Column(db.Text, nullable=True)
    hints = db.Column(db.Text, nullable=True)  # JSON-строка с массивом подсказок

    # --- аудит / итерации ---
    gemini_spec_json = db.Column(db.Text, nullable=True)
    opus_iterations = db.Column(db.Integer, nullable=False, default=0)
    gpt_audit_json = db.Column(db.Text, nullable=True)
    is_flagged = db.Column(db.Boolean, nullable=False, default=False)
    flag_reason = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(32), nullable=False, default='pending')
    # status values: pending, approved, flagged, skipped

    # ── P4 DEBT ─────────────────────────────────────────────────────
    # Задача, не решённая до конца суток выдачи, попадает в долг.
    # debt_status: NULL (не в долге) / 'active' (в долге) / 'burned' (сгорела)
    # 'intro' and 'optional' are short practice with no debt or deadline.
    # debt_until:   дата сгорания = target_date родительского сета + 7 дней
    debt_status = db.Column(db.String(16), nullable=True, default=None)
    debt_until  = db.Column(db.Date, nullable=True)

    # --- ответ пользователя ---
    user_answer = db.Column(db.Text, nullable=True)
    is_correct = db.Column(db.Boolean, nullable=True)
    answered_at = db.Column(db.DateTime, nullable=True)
    time_spent_seconds = db.Column(db.Integer, nullable=True)
    # 2026-09-15: сохраняем итог ИИ-проверки, чтобы после перезахода
    # показать то же самое (а не «только условие задачи»).
    ai_feedback = db.Column(db.Text, nullable=True)
    # 2026-09-15: отметка, что за эту строку уже начислено XP
    # (для задолженности/dedupe — не начислять дважды).
    xp_awarded = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    # USERS_STATS_V2: JSON-список URL фото решений (для админ-статистики)
    solution_photos_json = db.Column(db.Text, nullable=True)

    # D3 PIPELINE: описание геометрических построений и статус чертежа
    figure_json = db.Column(db.Text, nullable=True)
    # Статусы: no_description, has_description, figure_built,
    #          engine_rejected, human_verified, human_rejected
    figure_status = db.Column(db.String(32), nullable=False, default='no_description', index=True)
    # CH8: aux figure (чертёж с дополнительными построениями)
    aux_svg_path = db.Column(db.Text, nullable=True)
    has_aux = db.Column(db.Boolean, nullable=False, default=False)
    aux_reason = db.Column(db.Text, nullable=True)
    # Готовый SVG-чертёж из статики (static/daily_figures/<...>.svg).
    # Заполняется для задач банка FORMYLA_BANK.jsonl / file2, когда у
    # условия есть готовый чертёж. Отдаётся фронту как figure_url.
    figure_svg_path = db.Column(db.Text, nullable=True)

    # --- relationships ---
    daily_set = db.relationship('DailyTaskSet', back_populates='items')

    def __repr__(self):
        return (
            f'<DailyTaskItem #{self.id} set={self.daily_set_id} '
            f'pos={self.position} status={self.status!r}>'
        )

    # ── Нормализация формул (2026-10-11) ────────────────────────────
    # Голые \frac/\sqrt вне $...$ оборачиваем, а внутри формул чиним
    # дробь-через-слеш и √(...) без черты. См. daily_tasks/math_normalize.py.
    # validates — при записи (новые задачи), load-event ниже — при чтении
    # (старые строки и задачи из FORMYLA_BANK.jsonl) без пометки dirty.
    @validates('task_text', 'solution', 'reason')
    def _validate_math_text(self, key, value):
        return normalize_math_full(value) if isinstance(value, str) else value

    @validates('hints')
    def _validate_hints(self, key, value):
        return normalize_hints_json(value) if isinstance(value, str) else value


@event.listens_for(DailyTaskItem, 'load')
def _daily_item_normalize_on_load(target, context):
    for attr in ('task_text', 'solution', 'reason'):
        val = getattr(target, attr, None)
        if isinstance(val, str):
            fixed = normalize_math_full(val)
            if fixed != val:
                set_committed_value(target, attr, fixed)
    hints = getattr(target, 'hints', None)
    if isinstance(hints, str):
        fixed_hints = normalize_hints_json(hints)
        if fixed_hints != hints:
            set_committed_value(target, 'hints', fixed_hints)


class DailyGenerationJob(db.Model):
    """Фоновый джоб генерации «Задач дня».

    TZ Sec 3 (document lines 208–228).
    """

    __tablename__ = 'daily_generation_jobs'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    target_date = db.Column(db.Date, nullable=False, index=True)
    daily_set_id = db.Column(
        db.Integer,
        db.ForeignKey('daily_task_sets.id', ondelete='SET NULL'),
        nullable=True,
    )
    state = db.Column(db.String(32), nullable=False, default='queued')
    # state values: queued, running, completed, failed
    current_step = db.Column(db.String(64), nullable=True)
    # current_step values: 'build_profile', 'gemini_plan', 'opus_generate',
    #                      'gpt_audit', 'opus_fix', 'persist'
    progress_pct = db.Column(db.Integer, nullable=False, default=0)
    error_message = db.Column(db.Text, nullable=True)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    # --- relationships ---
    user = db.relationship('User', backref=db.backref('daily_generation_jobs', lazy='dynamic'))
    daily_set = db.relationship('DailyTaskSet', backref=db.backref('generation_jobs', lazy='dynamic'))

    __table_args__ = (
        db.UniqueConstraint('user_id', 'target_date', name='_daily_job_user_date_uc'),
    )

    def __repr__(self):
        return (
            f'<DailyGenerationJob #{self.id} user={self.user_id} '
            f'date={self.target_date} state={self.state!r}>'
        )


class TaskPool(db.Model):
    """Общий пул сгенерированных задач (10 шт.) для повторного использования.

    Ученики с одинаковым профилем (класс + темы + floor_level) получают
    один и тот же набор из пула, без повторного вызова AI.
    """

    __tablename__ = 'task_pool'

    id = db.Column(db.Integer, primary_key=True)
    cache_key = db.Column(db.String(64), nullable=False, unique=True)
    subject = db.Column(db.String(32), nullable=False)
    grade = db.Column(db.SmallInteger, nullable=False)
    profile_snapshot = db.Column(db.Text, nullable=False)  # JSON
    tasks = db.Column(db.Text, nullable=False)  # JSON-массив 10 задач
    specs = db.Column(db.Text, nullable=False)  # JSON-массив 10 spec'ов
    status = db.Column(db.String(16), nullable=False)
    valid_count = db.Column(db.SmallInteger, nullable=False)
    created_at = db.Column(db.DateTime, server_default=db.func.now())
    used_count = db.Column(db.Integer, server_default='0')
    expires_at = db.Column(db.DateTime, nullable=True)

    def __repr__(self):
        return (
            f'<TaskPool #{self.id} key={self.cache_key[:12]}… '
            f'grade={self.grade} status={self.status!r}>'
        )


class UserTaskAssignment(db.Model):
    """Привязка пользователя к пулу — какие 10 из 10 задач он получил."""

    __tablename__ = 'user_task_assignments'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    pool_id = db.Column(db.Integer, db.ForeignKey('task_pool.id'), nullable=False, index=True)
    task_positions = db.Column(db.Text, nullable=False)  # JSON-массив индексов [0,3,5,…]
    assigned_at = db.Column(db.DateTime, server_default=db.func.now())

    def __repr__(self):
        return (
            f'<UserTaskAssignment #{self.id} user={self.user_id} '
            f'pool={self.pool_id}>'
        )



class ThematicDaySet(db.Model):
    """Thematic-day generation set: all 10 tasks share ONE topic for a day.
    Used by daily_tasks/services.py (thematic day pipeline). One row per
    user per target_date; holds generation state + the produced tasks JSON.
    """
    __tablename__ = 'thematic_day_sets'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    target_date = db.Column(db.Date, nullable=False, index=True)
    subject = db.Column(db.String(100), nullable=True)
    class_level = db.Column(db.Integer, nullable=True)

    # state machine: generating, ready, failed
    status = db.Column(db.String(32), nullable=False, default='generating')
    triggered_by = db.Column(db.String(64), nullable=True)
    current_step = db.Column(db.String(64), nullable=True)
    progress_pct = db.Column(db.Integer, nullable=False, default=0)

    # produced content + diagnostics
    tasks_json = db.Column(db.Text, nullable=True)
    pipeline_log = db.Column(db.Text, nullable=True)
    error_message = db.Column(db.Text, nullable=True)
    total_cost_usd = db.Column(db.Float, nullable=False, default=0.0)

    # timestamps
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    generated_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('thematic_day_sets', lazy='dynamic'))

    __table_args__ = (
        db.UniqueConstraint('user_id', 'target_date', name='_thematic_set_user_date_uc'),
    )

    def __repr__(self):
        return (
            f'<ThematicDaySet #{self.id} user={self.user_id} '
            f'date={self.target_date} status={self.status!r}>'
        )


class PreGenQueue(db.Model):
    """Очередь предгенерации задач на завтра.

    После успешной генерации сегодняшнего сета система автоматически
    ставит в очередь генерацию на завтра. Если несколько пользователей
    запускают генерацию одновременно — запросы распределяются на 24 часа.

    Когда наступает target_date, ``enqueue_daily_generation()`` проверяет
    готовый ``TaskPool`` (через cache_key) и выдаёт задачи без LLM.
    """

    __tablename__ = 'pre_gen_queue'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    target_date = db.Column(db.Date, nullable=False, index=True)

    # cache_key совпадает с TaskPool.cache_key для данного профиля
    cache_key = db.Column(db.String(64), nullable=False, index=True)
    pool_id = db.Column(db.Integer, db.ForeignKey('task_pool.id', ondelete='SET NULL'), nullable=True, index=True)

    # queue state machine: queued -> generating -> ready / failed -> consumed
    status = db.Column(db.String(16), nullable=False, default='queued')
    profile_json = db.Column(db.Text, nullable=True)  # JSON-слепок профиля

    # rate-limiting: когда этот entry может начать генерацию
    release_at = db.Column(db.DateTime, nullable=True)
    # когда пул перестаёт быть актуальным (на случай, если не consumed)
    expires_at = db.Column(db.DateTime, nullable=True)

    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=True, onupdate=datetime.utcnow)

    user = db.relationship('User', backref=db.backref('pre_gen_queues', lazy='dynamic'))
    pool = db.relationship('TaskPool', backref=db.backref('pre_gen_entries', lazy='dynamic'))

    __table_args__ = (
        db.UniqueConstraint('user_id', 'target_date', name='_pregen_user_date_uc'),
    )

    def __repr__(self):
        return (
            f'<PreGenQueue #{self.id} user={self.user_id} '
            f'date={self.target_date} status={self.status!r}>'
        )


class GenConveyor(db.Model):
    """Конвейер круглосуточной предгенерации для всех пользователей.

    В отличие от PreGenQueue (1 запись на пользователя на завтра),
    GenConveyor планирует ВСЕ 7 подтем кураторского цикла для ВСЕХ
    пользователей. Воркер conveyor_worker() разбирает очередь
    последовательно: день 1 → день 2 → ... → день 7.

    Каждая запись = одна генерация пайплайна для конкретной подтемы.
    """

    __tablename__ = 'gen_conveyor'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    curator_subtopic = db.Column(db.String(128), nullable=False, index=True)
    day_index = db.Column(db.Integer, nullable=False)           # 1..7
    grade = db.Column(db.Integer, nullable=False)
    subject = db.Column(db.String(32), nullable=False, default='algebra')
    profile_json = db.Column(db.Text, nullable=True)
    cache_key = db.Column(db.String(64), nullable=True, index=True)
    pool_id = db.Column(db.Integer, db.ForeignKey('task_pool.id', ondelete='SET NULL'), nullable=True)
    status = db.Column(db.String(16), nullable=False, default='pending')
    priority = db.Column(db.Integer, nullable=False, default=0)  # 0=норм, 1=новый польз.
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    started_at = db.Column(db.DateTime, nullable=True)
    finished_at = db.Column(db.DateTime, nullable=True)
    error_message = db.Column(db.Text, nullable=True)

    user = db.relationship('User', backref=db.backref('gen_conveyor_entries', lazy='dynamic'))
    pool = db.relationship('TaskPool', backref=db.backref('gen_conveyor_entries', lazy='dynamic'))

    __table_args__ = (
        db.Index('idx_conveyor_fetch', 'status', 'priority', 'day_index', 'id'),
        db.UniqueConstraint('user_id', 'curator_subtopic', name='_conveyor_user_subtopic_uc'),
    )

    def __repr__(self):
        return (
            f'<GenConveyor #{self.id} user={self.user_id} '
            f'day={self.day_index} sub={self.curator_subtopic[:20]} '
            f'status={self.status!r}>'
        )


class LogicStart(db.Model):
    """One introductory period per student, independent of assessed skill."""
    __tablename__ = 'logic_starts'
    user_id = db.Column(db.Integer, db.ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    started = db.Column(db.Date, nullable=False)
    deferred = db.Column(db.Date)
    finished = db.Column(db.Date)
    promoted = db.Column(db.Boolean, nullable=False, default=False)


class LogicRetry(db.Model):
    """Timestamp of the first incorrect attempt, without storing the draft answer."""
    __tablename__ = 'logic_retries'
    item_id = db.Column(db.Integer, db.ForeignKey('daily_task_items.id', ondelete='CASCADE'),
                        primary_key=True)
    attempted_at = db.Column(db.DateTime, nullable=False)
