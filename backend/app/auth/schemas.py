from typing import Literal

from pydantic import BaseModel, Field


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    # El refresh va en la cookie HttpOnly "servilla_refresh" (el navegador no lo ve)
    refresh_token: str | None = None
    token_type: str = "bearer"
    role: str
    nombre_completo: str
    page_keys: list[str] = []
    debe_cambiar_clave: bool = False
    dias_para_vencer: int | None = None
    # El navegador cierra la sesión tras estos minutos sin que la persona haga nada
    inactividad_minutos: int = 120
    # Solo al terminar de configurar el segundo factor: se muestran una única vez
    codigos_respaldo: list[str] | None = None


class MfaPendiente(BaseModel):
    """La clave es correcta; falta el código del celular (o configurarlo)."""
    mfa_paso: Literal["verificar", "configurar"]
    mfa_token: str
    nombre_completo: str


class MfaTokenRequest(BaseModel):
    mfa_token: str


class MfaCodigoRequest(BaseModel):
    mfa_token: str
    codigo: str = Field(max_length=20)


class MfaQrNuevoRequest(BaseModel):
    """Cambio de celular: basta el token del paso de la clave. `codigo` se ignora
    (lo mandan los navegadores con el frontend viejo en caché)."""
    mfa_token: str
    codigo: str | None = Field(None, max_length=20)


class MfaConfiguracion(BaseModel):
    secreto: str
    uri: str


class MfaReconfiguracion(MfaConfiguracion):
    """QR nuevo (cambio de celular); el token sirve para confirmarlo en mfa/reactivar."""
    mfa_token: str


class CambioClaveRequest(BaseModel):
    clave_actual: str
    clave_nueva: str = Field(max_length=100)


class RefreshRequest(BaseModel):
    # Opcional: normalmente va en la cookie. Se acepta en el cuerpo para las sesiones
    # abiertas antes de la cookie (lo guardaban en localStorage).
    refresh_token: str | None = None


class LogoutRequest(BaseModel):
    refresh_token: str | None = None
    motivo: Literal["salida", "inactividad"] = "salida"


class UserMe(BaseModel):
    id: int
    username: str
    nombre_completo: str
    email: str | None
    rol: str
    activo: bool
    page_keys: list[str] = []
    dias_para_vencer: int | None = None
