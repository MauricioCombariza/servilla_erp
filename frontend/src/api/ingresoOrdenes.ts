import api from "./client";

export type Destino = "general" | "bcs" | "serial_cliente";
export type Campo =
  | "nombre" | "direccion" | "barrio" | "ciudad" | "departamento" | "telefono" | "celular" | "tipo_documento"
  | "documento" | "referencia" | "guia_cliente" | "orden_cliente" | "producto" | "consecutivo";
export type Datos = Partial<Record<Campo, string>>;

export interface Definicion {
  tipo: "excel" | "delimitado" | "ancho_fijo";
  columnas: Partial<Record<Campo, number | string | [number, number]>>;
  separador: string;
  encabezado: boolean;
  largo: number | null;
}

export interface LayoutCliente { id: number; nombre: string; destino: Destino; definicion: Definicion }

export interface Opciones {
  prueba: boolean;
  siguiente: number | null;
  f_radica: string;
  clientes: { entidad: string; servicio: string; cod_ser: string; ordenes: number }[];
  layouts: LayoutCliente[];
  sectores: string[];
  aplicador_activo: boolean;
  /** ESCRITURA_DIRECTA: si las órdenes se escriben en el ERP sin pasar por el SCO. */
  directa: "no" | "piloto" | "si";
}

export interface FilaEntrada { numero: number; datos: Datos; sector: string | null; errores_archivo: string[] }

export interface GuiaRevisada extends FilaEntrada {
  cod_sec: string;
  peso: number;
  valor: number;
  errores: string[];
  avisos: string[];
}

export interface Revision {
  guias: GuiaRevisada[];
  total: number;
  con_errores: number;
  con_avisos: number;
  valor_total: number;
  archivo_nombre: string | null;
  archivo_sha256: string | null;
  ya_ingresado_en: number | null;
}

export type OrdenGuias = "archivo" | "sector";

export interface OrdenNueva {
  numero: number;
  destino: Destino;
  entidad: string;
  servicio: string;
  cod_ser: string;
  comentario: string;
  f_radica: string;
  f_vence: string;
  nro_guia: number;
  ordenar_por: OrdenGuias;
  archivo_nombre: string | null;
  archivo_sha256: string | null;
  directa: boolean;
  filas: FilaEntrada[];
}

export interface Ingreso {
  id: number;
  orden: number;
  destino: Destino;
  prueba: boolean;
  entidad: string;
  servicio: string;
  guias: number;
  creado_en: string;
  serial_primero: string | null;
  serial_ultimo: string | null;
  estado: "en_cola" | "en_sco" | "ingresada" | "rechazada" | "error" | "anulada";
  mensaje: string | null;
  arrastre: "en_cola" | "en_sco" | "hecho" | "error" | null;
  arrastre_mensaje: string | null;
  puede_arrastre: boolean;
  directa: boolean;
  /** Devoluciones que sugirió la historia y las que falta decidir. */
  propuestas: number;
  por_revisar: number;
  /** Guías sin sector de una orden directa. */
  sin_sector: number;
}

export interface GuiaSector {
  secuencia: number;
  serial: string;
  ciudad: string;
  barrio: string;
  direccion: string;
  sector: string;
  se_puede: boolean;
}

export interface ListaSectores {
  orden: number;
  sin_sector: number;
  impresa: boolean;
  guias: GuiaSector[];
}

export interface Devolucion {
  secuencia: number;
  serial: string;
  ciudad: string;
  sector: string;
  propuesta: string;
  devolver: boolean | null;
  historia: string;
}

const entrada = (f: FilaEntrada): FilaEntrada => ({
  numero: f.numero, datos: f.datos, sector: f.sector, errores_archivo: f.errores_archivo,
});

export type FormatoGuia = "prueba" | "chica";
export interface OrdenImprimir {
  orden: number;
  entidad: string;
  servicio: string;
  guias: number;
  aliadas: number;
  sin_arrastre: number;
  ordenar_por: OrdenGuias;
  /** Qué falta para poder imprimirla: el arrastre o las devoluciones por revisar. */
  pendiente: string | null;
  por_revisar: number;
  sin_sector: number;
  formatos: FormatoGuia[];
  partes: number;
}

export const ingresoOrdenesApi = {
  ordenImprimir: (orden: number) => api.get<OrdenImprimir>(`/ingreso-ordenes/impresion/${orden}`).then((r) => r.data),
  guiasPdf: (orden: number, formato: FormatoGuia, parte: number) =>
    api.get<Blob>(`/ingreso-ordenes/impresion/${orden}/pdf`, { params: { formato, parte }, responseType: "blob", timeout: 180_000 })
      .then((r) => r.data),
  opciones: () => api.get<Opciones>("/ingreso-ordenes/opciones").then((r) => r.data),
  leer: (archivo: File, layoutId: number, entidad: string, servicio: string) => {
    const f = new FormData();
    f.append("archivo", archivo);
    f.append("layout_id", String(layoutId));
    f.append("entidad", entidad);
    f.append("servicio", servicio);
    return api.post<Revision>("/ingreso-ordenes/leer", f).then((r) => r.data);
  },
  revisar: (b: { destino: Destino; entidad: string; servicio: string; filas: FilaEntrada[] }) =>
    api.post<Revision>("/ingreso-ordenes/revisar", { ...b, filas: b.filas.map(entrada) }).then((r) => r.data),
  numeroLibre: (n: number) => api.get(`/ingreso-ordenes/numero/${n}`),
  crear: (o: OrdenNueva) =>
    api.post<Ingreso>("/ingreso-ordenes", { ...o, filas: o.filas.map(entrada) }).then((r) => r.data),
  historial: () => api.get<Ingreso[]>("/ingreso-ordenes").then((r) => r.data),
  arrastre: (id: number) => api.post(`/ingreso-ordenes/${id}/arrastre`),
  devoluciones: (id: number) => api.get<Devolucion[]>(`/ingreso-ordenes/${id}/devoluciones`).then((r) => r.data),
  decidir: (id: number, secuencias: number[], devolver: boolean) =>
    api.post(`/ingreso-ordenes/${id}/devoluciones`, { secuencias, devolver }),
  sectoresDe: (id: number, buscar: string) =>
    api.get<ListaSectores>(`/ingreso-ordenes/${id}/sectores`, { params: { buscar } }).then((r) => r.data),
  cambiarSector: (id: number, secuencias: number[], sector: string) =>
    api.post(`/ingreso-ordenes/${id}/sectores`, { secuencias, sector }),
  anular: (id: number) => api.post(`/ingreso-ordenes/${id}/anular`),
  guardarLayout: (l: Omit<LayoutCliente, "id">) =>
    api.put<LayoutCliente>("/ingreso-ordenes/layouts", l).then((r) => r.data),
};

export function errorDe(e: unknown, def: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof d === "string") return d;
  // 422 de validación: lista de {msg}
  if (Array.isArray(d) && d.length) return String(d[0]?.msg ?? def).replace(/^Value error, /, "");
  return def;
}
