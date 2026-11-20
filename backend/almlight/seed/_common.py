"""What every demo dataset shares: the demo password, the accounts, the start-up sequence and the closing of the
known password. A dataset (``demo.py``, ``climate.py``, ``safety.py``) supplies its data and builds its content;
this module decides nothing about the content.

The rules, the same for every dataset:

- a dataset loads once (it does nothing if its project exists);
- with ``adopt=False`` it never takes over an account it did not create: if one of its user names exists, nothing is
  loaded and a warning is logged (no role is granted to that account);
- the password is the well-known demo password only with ``ALMLIGHT_DEMO_SIGN_IN=true``, otherwise a random one that is
  still used for the electronic signatures of the approvals the seed runs;
- ``ALMLIGHT_DEMO_OPEN_ROLE`` opens the project to everyone who signs in;
- with sign-in off, :func:`close_demo_sign_in` replaces the known password of the accounts the seed created, once.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from almlight.core.config import Settings
from almlight.core.security import hash_password, verify_password
from almlight.modules.audit import service as audit
from almlight.modules.identity.models import User
from almlight.modules.identity.service import create_user
from almlight.modules.projects import service as projects
from almlight.modules.projects.models import Project, ProjectMember

log = logging.getLogger("almlight.seed")
DEMO_PASSWORD = "demo1234"


def ensure_user(db: Session, username: str, name: str, password: str, *, adopt: bool = False) -> User:
    """A demo account. ``adopt`` reuses an existing one (only the generic demo does); otherwise the caller has
    checked that no account of this name exists."""
    if adopt:
        existing = db.execute(select(User).where(User.username == username)).scalar_one_or_none()
        if existing is not None:
            return existing
    return create_user(db, None, username=username, display_name=name, password=password)


def first_admin(db: Session) -> User | None:
    """The oldest administrator: the creator of the demo projects."""
    return db.execute(select(User).where(User.is_admin.is_(True)).order_by(User.created_at)).scalars().first()


def load_project(
    db: Session, settings: Settings, *, label: str, key: str, name: str, template_key: str, description: str,
    users: Sequence[tuple[str, str, str]], adopt: bool = False,
) -> tuple[Project, dict[str, User], str] | None:
    """The common start of a dataset: ``None`` if the project exists or (without ``adopt``) a user name is taken,
    else the new project with its members, the accounts by user name and the password of the accounts."""
    if db.execute(select(Project.id).where(Project.key == key)).scalar():
        return None
    if not adopt:
        taken = db.execute(select(User.username).where(User.username.in_([n for n, _, _ in users]))).scalars().all()
        if taken:  # never adopt an account that was not created by this seed: no role goes to a real person
            log.warning("%s %s not loaded: the user name(s) %s already exist", label, key, ", ".join(sorted(taken)))
            return None
    password = DEMO_PASSWORD if settings.demo_sign_in else secrets.token_urlsafe(24)
    admin = first_admin(db)
    accounts = {username: ensure_user(db, username, display, password, adopt=adopt) for username, display, _ in users}
    project = projects.create_project(db, admin, key=key, name=name, template_key=template_key,
                                      description=description)
    for username, _, role in users:
        projects.set_member(db, admin, project, accounts[username], role)
    if settings.demo_open_role:  # everyone who signs in can open the project
        projects.update_project(db, admin, project, open_role=settings.demo_open_role)
    return project, accounts, password


def log_loaded(settings: Settings, label: str, key: str, usernames: Sequence[str]) -> None:
    if settings.demo_sign_in:
        log.warning("%s %s loaded (users %s, password '%s')", label, key, "/".join(usernames), DEMO_PASSWORD)
    else:
        log.warning("%s %s loaded (the demo users cannot sign in%s)", label, key,
                    f"; every signed-in user is {settings.demo_open_role}" if settings.demo_open_role else "")


def close_demo_sign_in(db: Session, project_key: str, usernames: Sequence[str]) -> None:
    """Give the demo users a fresh random password nobody knows (audited), once.

    With ``demo_sign_in`` off this runs at every start, also on an installation that was started once with sign-in
    on and so still has the known password. It touches only the accounts this seed created (members of the project
    with one of the demo names) and only while they still have the known demo password, so a restart changes nothing a
    second time and writes no further audit entries. Existing sessions and API tokens are not touched.

    The check is one password verification per demo account and start. It is not replaced by a cheaper marker (an
    audit entry or a flag): the known password can be set again by hand, and a marker would then skip exactly the
    account the rule is meant to close. At most five verifications at a start is the price of that guarantee.
    """
    project = db.execute(select(Project).where(Project.key == project_key)).scalar_one_or_none()
    if project is None:
        return
    members = select(ProjectMember.user_id).where(ProjectMember.project_id == project.id)
    demo_users = db.execute(
        select(User).where(User.username.in_(list(usernames)), User.id.in_(members))
    ).scalars().all()
    known = [u for u in demo_users if u.password_hash and verify_password(u.password_hash, DEMO_PASSWORD)]
    for user in known:
        user.password_hash = hash_password(secrets.token_urlsafe(24))
        audit.record(db, actor=None, action="user.password_changed", entity_type="user", entity_id=user.id,
                     summary=f"{user.username} changed the password",  # an existing, translated text
                     details={"reason": "demo sign-in switched off: random password"})
    if known:
        db.commit()


__all__ = ("DEMO_PASSWORD", "ensure_user", "first_admin", "load_project", "log_loaded", "close_demo_sign_in")
