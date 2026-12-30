from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = Field(...)
    bases_web_url: str = ""
    # Imágenes de guía del servidor legado: https://host/guias (sin valor por defecto: vacío = deshabilitado).
    # Con imagenes_legado_ca (ruta a un .pem) se verifica el certificado TLS; sin él no se verifica.
    imagenes_legado_url: str = ""
    imagenes_legado_ca: str = ""

    jwt_secret: str = Field(...)
    jwt_algorithm: str = "HS256"
    # Token de acceso corto: se renueva con el refresh mientras la sesión siga viva
    jwt_access_expire_minutes: int = 5

    # Sesión: cierre a las 2 horas sin actividad y máximo 24 horas (decisión del
    # 2026-11-20; PR-12 dice 10 minutos, hay que ajustar la política o registrar la excepción).
    # Cada sesión vive en la tabla sesiones; cerrarla corta el acceso de inmediato.
    sesion_inactividad_minutos: int = 120
    sesion_max_horas: int = 24
    # Bloqueo de la cuenta tras N intentos fallidos seguidos (PR-12; CSI-065 control 17)
    login_max_intentos: int = 5
    login_bloqueo_minutos: int = 15
    # Segundo factor (código del celular) obligatorio para todos (FGS 21/66). Quien no lo
    # tenga configurado lo configura al entrar. MFA_CLAVE_CIFRADO: llave Fernet para el
    # secreto; vacía = derivada de JWT_SECRET.
    mfa_obligatorio: bool = True
    mfa_clave_cifrado: str = ""

    # Cambio periódico de contraseñas del ERP (SER-MNT-PR-02 §20.3: 45 días para usuarios y
    # administradores; el banco exige entre 20 y 45). Aviso unos días antes de que venza.
    clave_vigencia_dias: int = 45
    clave_aviso_dias: int = 7
    clave_min_largo: int = 12
    clave_historial: int = 5  # no se puede repetir ninguna de las últimas N claves

    # Llave del script que sube propuestas de tareas (revisión de correos) a Seguimiento.
    # Solo permite crear propuestas; las tareas reales las aprueba un administrador en la
    # página. Vacía = recepción apagada. Generar: python -c "import secrets;print(secrets.token_urlsafe(32))"
    seguimiento_propuestas_llave: str = ""

    # "Revisar mis correos" en Seguimiento > Desde correo (app/services/revision_correos.py):
    # lee los buzones por IMAP, Gemini resume y propone tareas, y marca leídos los revisados.
    # Solo lo ve el usuario CORREO_REVISION_USUARIO (username); vacío = botón apagado.
    correo_revision_usuario: str = ""
    correo_corp1_usuario: str = "mauricio.combariza@gruposervilla.com"
    correo_corp1_pass: str = ""  # contraseña de aplicación de Google
    correo_personal_usuario: str = "mcombarizav@gmail.com"
    correo_personal_pass: str = ""
    gemini_api_key: str = ""
    gemini_modelo: str = "gemini-3.8-flash"
    # Si el principal está saturado (503/429) o retirado (404), se prueban estos en orden
    gemini_modelos_respaldo: str = "gemini-3.5-flash,gemini-3.5-flash-lite"

    # Envío de correos (app/services/correo_envio.py) por SMTP de Google Workspace con
    # contraseña de aplicación. Hoy lo usa /pendientes-entrega para mandar los pendientes a
    # los contactos de seguimiento de cada courier. Clave vacía = envío apagado.
    correo_envio_usuario: str = "gestion@servilla.com.co"
    correo_envio_pass: str = ""
    correo_envio_nombre: str = "Servilla - Gestión"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587

    allowed_origins: str = "http://localhost:5173"
    environment: str = "development"

    imile_storage_state_path: str = "backend/.secrets/imile_session.json"

    # Sesión de iMile del flujo de ingreso de paquetes (app/services/imile_sesion.py)
    imile_user: str = ""
    imile_pass: str = ""
    imile_sesion_state_path: str = ""  # vacío → backend/.secrets/imile_sesion.json
    # Ingreso real de paquetes en iMile (Paso 2.5). Apagado hasta validarlo contra iMile real.
    imile_ingreso_activo: bool = False
    # Tope de cada ingreso en iMile: si se cuelga, se guarda como error y suelta el navegador
    # (un solo navegador atiende a todos: si no, la pantalla queda "Esperando a iMile…")
    imile_ingreso_timeout_s: float = 45
    # Total de paquetes de la tula consultado en iMile al abrirla (Paso 2.3). Solo lectura.
    imile_consulta_tula_activa: bool = False
    # Asignación de los paquetes del mensajero en iMile (Paso 3.3, "Asignar repartidor").
    # Solo corre cuando alguien presiona "Asignar en iMile".
    imile_asignacion_activa: bool = True
    # Base de despacho que solo trae "Waybill No.": nombre, teléfono y dirección se traen de
    # la consulta central de iMile (imile_consulta_central.py). Solo lectura.
    imile_consulta_central_activa: bool = True
    # Graba UNA descarga real de tula en iMile al abrir la primera tula (imile_descarga_grabacion.py)
    imile_grabar_descarga: bool = False
    # Consulta del tracking de cada guía entregada después de cargar el informe Delivered
    # (imile_tracking.py): hora de llegada a la estación y novedades. Solo lectura.
    imile_tracking_activo: bool = False
    # ETL legacy.guiaNNNN → operacion.guias cada 10 min (etl_guias.py). En pruebas no arranca.
    etl_guias_activo: bool = True
    # S6: llaves del cifrado de campos personales de operacion.guias (cifrado_s6.py). Son
    # archivos montados como secrets de Docker, nunca valores en el .env. Sin ellas, el ETL
    # no corre (no escribe nada en claro).
    s6_llave_archivo: str = "/run/secrets/s6_llave"
    s6_indice_archivo: str = "/run/secrets/s6_indice"
    # Ingreso de órdenes (ingreso_ordenes.py). La llave cifra el archivo en el puente; el replicador
    # tiene la misma. Sin ella no se puede enviar. Es otra distinta de las S6.
    ordenes_llave_archivo: str = "/run/secrets/ordenes_puente"
    # Encendido: el SCO escribe en /datos/guias/erp_prueba/ y no en los datos reales
    ingreso_ordenes_prueba: bool = True
    # Correr arrastre al ingresar la orden. Encender solo con arr_erp.prg y el replicador nuevo instalados
    ingreso_arrastre: bool = False
    # Crear planillas de ciudades (planilla_ciudad_crear.py). Encender solo con plan_ciu.prg y el replicador
    # nuevo instalados
    planilla_ciudad_crear: bool = False
    # Corte del SCO (escritura_guias.py): "no" = todo sale por el puente y escribe el SCO; "piloto" = solo
    # las órdenes marcadas como directas al ingresarlas viven en el ERP; "si" = el ERP escribe todo
    escritura_directa: Literal["no", "piloto", "si"] = "no"
    # Histórico del SCO de cada destino. El de los clientes generales cambia con el año
    ingreso_historico_general: str = "2601"
    ingreso_historico_bcs: str = "8853"
    ingreso_historico_serial_cliente: str = "8851"
    # Pantalla de buscar (paso 7 de la Ola 1): "guias" lee operacion.guias (serial, cédula y
    # teléfono); "bases_web" vuelve a la consulta vieja al MariaDB del WEB sin desplegar código.
    # La búsqueda por nombre sigue en bases_web con cualquiera de los dos valores.
    buscar_fuente: str = "guias"
    # /pendientes-entrega (paso 7, consumidor 2): "bases_web" lee bases_web.histo (4:00); "guias" lee
    # operacion.guias (al día cada 10 min) con el mensajero de planillas, luego el del legado y al final
    # el traído de histo (operacion.guias_mensajero). En "guias" desde el 2026-12-07, cuando
    # comparar_pendientes cuadró; para volver a histo: PENDIENTES_FUENTE=bases_web en infra/.env.
    pendientes_fuente: str = "guias"
    # Ciudades de /planillas (paso 7, consumidor 3): "bases_web" lee ciudad1 de bases_web.histo por
    # planilla o lot_esc; "guias" la lee de operacion.guias (al día cada 10 min, sin descifrar nada).
    # En "guias" desde el 2026-12-09: comparar_planillas --dias 30 cuadró 46.732 de 46.732 seriales
    # (histo 521 s, guias 1,2 s). Para volver a histo: PLANILLAS_FUENTE=bases_web en infra/.env.
    planillas_fuente: str = "guias"
    # Detalle de /imagenes (paso 7, consumidor 4): "bases_web" lee histo por serial exacto; "guias" lee
    # operacion.guias, descifra nombre y dirección de esa fila y lo registra en audit.accesos (S4).
    # La lista de /imagenes (por nombre o dirección) sigue en bases_web con cualquiera de los dos.
    # En "guias" desde el 2026-12-09: comparar_imagenes (189 seriales en las dos) solo encontró
    # diferencias donde guias está más al día (retorno, planilla, cod_men, f_lleva vacía) o más
    # completo (histo corta dirdes1 en 43 caracteres). Para volver: IMAGENES_FUENTE=bases_web.
    imagenes_fuente: str = "guias"
    # Gestión de seriales (Flujo 3 de la carga masiva): "csv" = se sube dashboard.csv a mano
    # (updateDashboard.py, que lee bases_web.histo); "guias" = el ERP la arma desde
    # operacion.guias a diario a las 03:35 (gestion_guias.py, mismos ajustes que el script).
    # En "guias" desde el 2026-12-10: comparar_gestion --dias 60 dio 131.424 de 131.424 seriales
    # idénticos en todos los campos (histo 201 s, guias 4 s). Los 34 que solo trae histo son basura
    # de histo: órdenes viejas (96514-105832) con f_emi mal digitada (2708, 4201, 7082…) que el
    # filtro de texto deja pasar y el ffill del script mete en la ventana, y filas sin serial.
    # Para volver al CSV: GESTION_FUENTE=csv en infra/.env.
    gestion_fuente: str = "guias"
    # Además de la corrida diaria, después de cada corrida del ETL pasa a seriales_gestion las guías
    # que cambiaron (gestion_guias.actualizar_cambiadas), para que /planillas vea el mismo día lo que
    # se escanea en el SCO. Solo con GESTION_FUENTE=guias. Para apagarlo: GESTION_INCREMENTAL=false.
    gestion_incremental: bool = True
    # Generar DAT BCS (paso 7, consumidor 6): "bases_web" lee las filas de la orden de bases_web.histo;
    # "guias" las lee de operacion.guias (generar_dat_guias.py), descifra cédula y nombre de esa orden
    # y lo registra en audit.accesos (S4, recurso generar_dat). Sigue en "bases_web" hasta que
    # scripts/comparar_generar_dat.py cuadre con órdenes reales; después: GENERAR_DAT_FUENTE=guias.
    generar_dat_fuente: str = "bases_web"

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @property
    def cookie_segura(self) -> bool:
        """Cookie solo por HTTPS, salvo en pruebas y desarrollo local (http)."""
        return self.environment not in ("test", "development")

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",")]


settings = Settings()
