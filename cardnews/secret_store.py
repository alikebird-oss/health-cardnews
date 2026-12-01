"""노트북에서 써야 하는 비밀 값(검색용 Facebook 토큰)을 파일이 아닌 Windows 자격 증명 관리자에 보관한다."""
from __future__ import annotations

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "health-cardnews"


def get_secret(name: str) -> str | None:
    return keyring.get_password(SERVICE, name)


def set_secret(name: str, value: str) -> None:
    keyring.set_password(SERVICE, name, value)


def delete_secret(name: str) -> None:
    try:
        keyring.delete_password(SERVICE, name)
    except PasswordDeleteError:
        pass
