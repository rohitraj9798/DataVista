"""Database-backed temporary rate limits for authentication endpoints."""

import hashlib
import hmac
import math
from datetime import datetime, timedelta, timezone

from flask import current_app
from sqlalchemy import and_, case, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from .extensions import db
from .models import AuthRateLimit


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _key_digest(key):
    secret = current_app.config["SECRET_KEY"].encode("utf-8")
    return hmac.new(secret, key.encode("utf-8"), hashlib.sha256).hexdigest()


def _consume_rule(key_hash, limit, window_seconds, now):
    window = timedelta(seconds=window_seconds)
    if db.engine.dialect.name == "sqlite":
        table = AuthRateLimit.__table__
        columns = table.c
        expired = columns.expires_at <= now
        blocked = and_(
            columns.blocked_until.is_not(None),
            columns.blocked_until > now,
        )
        next_attempts = case(
            (expired, 1),
            (blocked, columns.attempts),
            else_=columns.attempts + 1,
        )
        statement = sqlite_insert(AuthRateLimit).values(
            key_hash=key_hash,
            attempts=1,
            window_started_at=now,
            expires_at=now + window,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[columns.key_hash],
            set_={
                "attempts": next_attempts,
                "window_started_at": case(
                    (expired, now),
                    else_=columns.window_started_at,
                ),
                "expires_at": case(
                    (expired, now + window),
                    else_=columns.expires_at,
                ),
                "blocked_until": case(
                    (expired, None),
                    (blocked, columns.blocked_until),
                    (next_attempts > limit, columns.expires_at),
                    else_=None,
                ),
            },
        )
        db.session.execute(statement)
        record = db.session.execute(
            select(AuthRateLimit).where(AuthRateLimit.key_hash == key_hash)
        ).scalar_one()
        if record.blocked_until and now < record.blocked_until:
            return math.ceil((record.blocked_until - now).total_seconds())
        return 0

    for attempt in range(2):
        try:
            with db.session.begin_nested():
                record = db.session.execute(
                    select(AuthRateLimit)
                    .where(AuthRateLimit.key_hash == key_hash)
                    .with_for_update()
                ).scalar_one_or_none()
                if record is None:
                    db.session.add(
                        AuthRateLimit(
                            key_hash=key_hash,
                            attempts=1,
                            window_started_at=now,
                            expires_at=now + window,
                        )
                    )
                    retry_after = 0
                else:
                    window_end = record.window_started_at + window
                    if record.blocked_until and now < record.blocked_until:
                        retry_after = math.ceil(
                            (record.blocked_until - now).total_seconds()
                        )
                    elif now >= window_end:
                        record.attempts = 1
                        record.window_started_at = now
                        record.blocked_until = None
                        record.expires_at = now + window
                        retry_after = 0
                    else:
                        record.attempts += 1
                        if record.attempts > limit:
                            record.blocked_until = window_end
                            retry_after = math.ceil(
                                (window_end - now).total_seconds()
                            )
                        else:
                            retry_after = 0
                db.session.flush()
            return retry_after
        except IntegrityError:
            if attempt:
                raise
    raise RuntimeError("Could not update authentication rate-limit state.")


def consume_rate_limits(rules):
    """Consume each ``(key, limit, window_seconds)`` rule and return a retry delay."""
    now = _utcnow()
    db.session.execute(
        delete(AuthRateLimit).where(AuthRateLimit.expires_at <= now)
    )
    retry_after = 0
    for key, limit, window_seconds in rules:
        if limit < 1 or window_seconds < 1:
            raise ValueError("Rate limits and their windows must be positive.")
        retry_after = max(
            retry_after,
            _consume_rule(_key_digest(key), limit, window_seconds, now),
        )
    db.session.commit()
    return retry_after or None


def clear_rate_limit(key):
    """Clear one successful login's account-and-IP bucket."""
    db.session.execute(
        delete(AuthRateLimit).where(AuthRateLimit.key_hash == _key_digest(key))
    )
    db.session.commit()
