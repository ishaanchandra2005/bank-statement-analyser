"""Signing in and out, and the Super Admin's list of users."""

from typing import Annotated, cast

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response
from sqlalchemy import select

from app.api.deps import COOKIE, AccountDep, SessionDep, SettingsDep, require_super_admin
from app.enums import Role
from app.models import User
from app.schemas import (
    CaptchaView,
    FieldError,
    LoginForm,
    NewUser,
    OwnPassword,
    UserChange,
    UserView,
)
from app.services import accounts
from app.services.captcha import Captcha
from app.services.errors import InputRejected

router = APIRouter(prefix="/api/auth", tags=["auth"])
users = APIRouter(prefix="/api/users", tags=["users"], dependencies=[Depends(require_super_admin)])


def _captcha(request: Request) -> Captcha:
    return cast(Captcha, request.app.state.captcha)


CaptchaDep = Annotated[Captcha, Depends(_captcha)]
TokenDep = Annotated[str | None, Cookie(alias=COOKIE)]


@router.get("/captcha")
def captcha(captcha: CaptchaDep, settings: SettingsDep) -> CaptchaView:
    if not settings.captcha:
        return CaptchaView(id="", image="")
    challenge = captcha.issue()
    return CaptchaView(id=challenge.id, image=challenge.image)


@router.post("/login")
def login(
    form: LoginForm,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    captcha: CaptchaDep,
) -> UserView:
    # The picture code is checked first, and a wrong one does not count towards the lock.
    if settings.captcha and not captcha.verify(form.captcha_id, form.captcha_answer):
        raise InputRejected.single(
            "captchaAnswer", "The code does not match the picture. Try the new one."
        )
    user, token = accounts.sign_in(session, settings, form.email, form.password)
    response.set_cookie(
        COOKIE,
        token,
        max_age=settings.session_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=settings.secure_cookies,
        path="/api",
    )
    return UserView.of(user)


@router.post("/logout", status_code=204)
def logout(response: Response, session: SessionDep, token: TokenDep = None) -> None:
    accounts.sign_out(session, token)
    response.delete_cookie(COOKIE, path="/api")


@router.get("/me")
def me(account: AccountDep) -> UserView:
    return UserView.of(account)


@router.post("/password", status_code=204)
def change_own_password(form: OwnPassword, account: AccountDep, session: SessionDep) -> None:
    if not accounts.password_matches(form.current, account.password_hash):
        raise InputRejected.single("current", "The current password is wrong.")
    accounts.check_new_password(form.password)
    account.password_hash = accounts.hash_password(form.password)
    session.commit()


@users.get("")
def list_users(session: SessionDep) -> list[UserView]:
    found = session.scalars(select(User).order_by(User.role.desc(), User.email))
    return [UserView.of(user) for user in found]


@users.post("", status_code=201)
def create_admin(form: NewUser, session: SessionDep) -> UserView:
    """There is one Super Admin; everyone added here is an Admin."""
    email = form.email.strip().lower()
    if accounts.find_user(session, email):
        raise InputRejected.single("email", "There is already a user with this email.")
    accounts.check_new_password(form.password)
    user = User(
        email=email,
        name=form.name.strip(),
        role=Role.ADMIN,
        password_hash=accounts.hash_password(form.password),
    )
    session.add(user)
    session.commit()
    return UserView.of(user)


@users.patch("/{user_id}")
def change_user(user_id: int, form: UserChange, session: SessionDep) -> UserView:
    user = session.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User not found.")
    if form.active is not None and form.active != user.active:
        if user.role == Role.SUPER_ADMIN:
            raise InputRejected([FieldError(field="", message="The Super Admin stays active.")])
        user.active = form.active
        if not user.active:
            accounts.sign_out_everywhere(session, user)
    if form.password is not None:
        accounts.check_new_password(form.password)
        user.password_hash = accounts.hash_password(form.password)
        user.wrong_passwords = 0
        user.locked_until = None  # a new password also lifts a lock
        accounts.sign_out_everywhere(session, user)
    session.commit()
    return UserView.of(user)
