import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, false, true, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

STATUSES = ["draft", "collecting", "review", "needs_info", "submitted", "done", "cancelled"]
# Клиент может править анкету и документы только в этих статусах.
EDITABLE_STATUSES = ("draft", "collecting", "needs_info")
# Статусы, которые выставляет сотрудник. draft/collecting выставляются только действиями клиента.
OPERATOR_STATUSES = ("review", "needs_info", "submitted", "done", "cancelled")
# Открытые дела, которые ждут работы офиса.
QUEUE_STATUSES = ("review", "needs_info", "submitted")

ROLES = ("client", "operator", "admin")
STAFF_ROLES = ("operator", "admin")


def _uuid() -> str:
    return uuid.uuid4().hex


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200), default="")
    lang: Mapped[str] = mapped_column(String(5), default="de")
    # client | operator | admin (суперадмин: всё, что оператор, плюс сотрудники и журнал)
    role: Mapped[str] = mapped_column(String(16), default="client", server_default="client")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    cases: Mapped[list["Case"]] = relationship(
        back_populates="user", cascade="all, delete-orphan", foreign_keys="Case.user_id"
    )

    @property
    def is_staff(self) -> bool:
        return self.role in STAFF_ROLES

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class Case(Base):
    """Дело клиента по одной услуге. Все данные, чат и документы привязаны к case_id."""

    __tablename__ = "cases"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id"), index=True)
    service_key: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="draft")
    answers: Mapped[dict] = mapped_column(JSON, default=dict)
    # Выбранный вариант срочности и цена на момент заказа (евро, со сборами); None — цена по запросу.
    option_key: Mapped[str | None] = mapped_column(String(20), nullable=True)
    price_eur: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Общий номер заказа для нескольких путешественников одной поездки.
    order_ref: Mapped[str | None] = mapped_column(String(12), nullable=True, index=True)
    assigned_to: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Документ-сервис: черновик текста (Markdown) и его состояние: "" | generating | ready | failed
    draft: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_state: Mapped[str] = mapped_column(String(16), default="", server_default="")
    # Чат дела: True — клиент общается с сотрудником, бот молчит. Отметки «прочитано» для значков новых сообщений.
    chat_with_staff: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    client_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    staff_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Подача в организацию: номер заявки, сбор, даты подачи/решения/напоминания, запись на приём (см. app/submission.py)
    submission: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payment_ref: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )

    user: Mapped[User] = relationship(back_populates="cases", foreign_keys=[user_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assigned_to])
    notes: Mapped[list["CaseNote"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="CaseNote.id"
    )
    messages: Mapped[list["Message"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="Message.id"
    )
    documents: Mapped[list["Document"]] = relationship(
        back_populates="case", cascade="all, delete-orphan", order_by="Document.created_at"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    # user — клиент, assistant — ИИ-помощник, staff — сотрудник, system — уведомление (статус, проверка документа)
    role: Mapped[str] = mapped_column(String(10))
    content: Mapped[str] = mapped_column(Text)
    author_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    doc_id: Mapped[str | None] = mapped_column(String(32), nullable=True)  # вложение: документ этого дела
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    case: Mapped[Case] = relationship(back_populates="messages")
    author: Mapped[User | None] = relationship()


DELIVERABLE_KIND = "deliverable"  # готовый результат от нас (например, DOCX бизнес-плана); клиент не может удалить
CHAT_KIND = "chat"  # файл из чата, тип которого ещё не определён (ИИ или сотрудник назначит)


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    kind: Mapped[str] = mapped_column(String(64))
    original_name: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(80))
    content_type: Mapped[str] = mapped_column(String(50))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    # Решение сотрудника: "" | accepted | rejected (+ причина для клиента)
    review: Mapped[str] = mapped_column(String(16), default="", server_default="")
    review_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Проверка ИИ: "" | pending | ok | warn | skipped (+ короткий итог)
    ai_status: Mapped[str] = mapped_column(String(16), default="", server_default="")
    ai_note: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    case: Mapped[Case] = relationship(back_populates="documents")


class CaseNote(Base):
    """Заметка сотрудника по делу. to_client=True — сообщение клиенту (видно в кабинете), иначе внутренняя."""

    __tablename__ = "case_notes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(ForeignKey("cases.id"), index=True)
    author_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    to_client: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    case: Mapped[Case] = relationship(back_populates="notes")
    author: Mapped[User | None] = relationship()


class AuditLog(Base):
    """Журнал действий без персональных данных: только id и тип события."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    case_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(60))
    # Короткая деталь без ПД, например "review->needs_info" или id сотрудника.
    detail: Mapped[str] = mapped_column(String(120), default="", server_default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


CONVERSATION_STATUSES = ("bot", "waiting", "operator", "closed")


class Conversation(Base):
    """Диалог с клиентом в одном канале. web — виджет на сайте (привязан к сессии браузера,
    а после входа и к пользователю), whatsapp — номер клиента в WhatsApp.
    status: bot — отвечает бот; waiting — клиент позвал сотрудника; operator — ведёт сотрудник; closed."""

    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    channel: Mapped[str] = mapped_column(String(16), index=True)
    wa_id: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    contact_name: Mapped[str] = mapped_column(String(120), default="")
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="bot", index=True)
    assigned_to: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    lang: Mapped[str] = mapped_column(String(5), default="de")
    unread: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_message_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)

    user: Mapped[User | None] = relationship(foreign_keys=[user_id])
    assignee: Mapped[User | None] = relationship(foreign_keys=[assigned_to])
    messages: Mapped[list["ChatMessage"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan", order_by="ChatMessage.id"
    )


class ChatMessage(Base):
    __tablename__ = "chat_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(10))  # client | bot | operator | system
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    # id сообщения в WhatsApp: Meta может прислать одно событие дважды
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    author: Mapped[User | None] = relationship()


class InsuranceClick(Base):
    """Переход клиента к страховщику по партнёрской ссылке: для сверки комиссии. Без персональных данных, кроме user_id."""
    __tablename__ = "insurance_clicks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    offer_key: Mapped[str] = mapped_column(String(64), index=True)
    source: Mapped[str] = mapped_column(String(32), default="")
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    case_id: Mapped[str | None] = mapped_column(ForeignKey("cases.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)


class ExtToken(Base):
    """Ключ расширения Chrome сотрудника. Храним только SHA-256 ключа; сам ключ показывается один раз."""
    __tablename__ = "ext_tokens"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    label: Mapped[str] = mapped_column(String(80), default="")
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    user: Mapped["User"] = relationship()
