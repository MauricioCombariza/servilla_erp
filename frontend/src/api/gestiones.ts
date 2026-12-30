import api from "./client";
import type { PlanillaResumen, SerialGestion } from "@/types/domain";

export interface RecalcularRequest {
  fecha_desde?: string;
  fecha_hasta?: string;
  cliente_id?: number;
  cod_men?: string;
  solo_precio_cero?: boolean;
}

export interface RecalcularResult {
  seriales_actualizados: number;
  seriales_sin_precio: number;
  errores: string[];
}

export interface PlanillaActionResult {
  planilla: string;
  seriales_actualizados: number;
}

export interface BloquearRangoRequest {
  fecha_desde: string;
  fecha_hasta: string;
  cod_men?: string;
}

export interface BloquearRangoResult {
  seriales_actualizados: number;
  planillas_afectadas: number;
}

export interface MarcarRevisadaResult {
  planilla: string;
  revisada: boolean;
}

export interface BulkPatchItem {
  id: number;
  precio_mensajero?: number;
  precio_cliente?: number;
  cod_men?: string;
  mensajero_id?: number;
}

export interface BulkPatchResult {
  actualizados: number;
}

export interface PrecioCourierRequest {
  precio_local: number;
  precio_nacional: number;
}

export interface PrecioCourierResult {
  planilla: string;
  seriales_actualizados: number;
  bogota: number;
  nacional: number;
}

export interface CiudadGrupo {
  ciudad: string;
  ambito: string;  // 'bogota' | 'nacional'
  seriales: number;
}

export interface PrecioCiudadesRequest {
  precio_local: number;
  precio_nacional: number;
  ciudades_local: string[];
  ciudades_nacional: string[];
}

export interface PrecioCiudadesResult {
  planilla: string;
  seriales_actualizados: number;
  local: number;
  nacional: number;
  sin_ciudad: number;
}

/** Lo que tiene el SCO de una planilla y qué parte ya está en la gestión del ERP. */
export interface PlanillaSco {
  planilla: string;
  guias: number;
  entregas: number;
  devoluciones: number;
  pendientes: number;
  en_gestion: number;
  otra_planilla: number;
  sin_cliente: number;
  clientes_sin_mapear: string[];
  courier_excluido: number;
  fuera_de_fecha: number;
  en_espera: number;
  dato_sco: string | null;
}

export interface EstadisticaOrden {
  orden: string;
  no_entidad: string | null;
  f_emi: string | null;
  guias: number;
  devoluciones: number;
  entregas: number;
  pendientes: number;
  dias_entrega_prom: number | null;
}

/** Opción 9 del menú `plan` del SCO (PLA_EST): estadísticas de una planilla-lleva. */
export interface EstadisticasPlanilla {
  planilla: string;
  cod_men: string | null;
  mensajeros: string[];
  ordenes: EstadisticaOrden[];
  total: EstadisticaOrden;
  pct_devolucion: number;
  pct_entrega: number;
  pct_pendiente: number;
  excluidas_cajonera: number;
  festivos_fuente: string;
}

export interface SectorLleva {
  cod_sec: string;
  sector_digitado: string;
  guias: number;
  ordenes: string[];
}

export interface DetalleSector {
  sector: string;
  alias: string;
  localidad: string;
  homologos: { cod_sec: string; definicion: string }[];
  guias_cajonera: number;
  guias_j_escaneadas: number;
}

/** Opción 4 del menú `plan` del SCO, solo consulta: qué se llevaría el operador. */
export interface VistaPreviaLleva {
  cod_men: string;
  operador: string | null;
  sectores_ant: string[];
  sectores_digitados: string[];
  descartados: string[];
  sin_homologos: string[];
  homologos: Record<string, string[]>;
  sectores: SectorLleva[];
  total_guias: number;
  detalle_sectores: DetalleSector[];
  /** Guías de estos sectores que van en la otra clase de planilla (directa o por el SCO). */
  otras_guias: number;
}

/** Planilla-lleva creada en el ERP: el replicador la sube al SCO y plan_erp.prg la aplica. */
export interface EnvioLleva {
  id: number;
  cod_men: string;
  operador: string | null;
  sectores: string[];
  quitados: string[];
  guias: number;
  creado_en: string;
  estado: "en_cola" | "en_sco" | "aplicado" | "rechazado" | "error" | "anulado";
  planilla: string | null;
  aplicadas: number | null;
  omitidas: number | null;
  mensaje: string | null;
  entregado_en: string | null;
  resuelto_en: string | null;
  /** La escribió el ERP, sin pasar por el SCO. */
  directo: boolean;
}

export interface EstadoAplicador {
  /** ESCRITURA_DIRECTA */
  directa: "no" | "piloto" | "si";
  activo: boolean;
  visto_en: string | null;
  valor: string | null;
}

/** Planilla que salió para un courier de ciudades (planilla_ciudades.PRG del legado). */
export interface PlanillaCiudad {
  planilla: string;
  f_lleva: string;
  cod_men: string;
  courier: string | null;
  ordenes: string[];
  /** Guías que ya llegaron al ERP: son las que van en el Excel. */
  guias: number;
  /** Total que anotó el SCO al planillar. */
  guias_sco: number;
  destinatarios: string[];
  enviada_en: string | null;
  enviada_a: string | null;
  /** Fecha que llevaba ese envío. null: la de creación. */
  enviada_con_fecha: string | null;
}

/** Ficha de cajonera (FIS): un sector de una orden, listo para planillar. */
export interface FisCiudad {
  fis: string;
  cod_sec: string;
  orden: string;
  entidad: string;
  sobres: number;
}

/** FIS encontrada por la orden, con las ciudades a las que va. */
export interface FisOrden extends FisCiudad {
  departamento: string;
  /** "TUNJA (12)" */
  ciudades: string[];
  /** Todas sus guías son del courier. Si no, `aviso` dice por qué. */
  marcada: boolean;
  aviso: string | null;
}

export interface FisPorOrden {
  fis: FisOrden[];
  otros: { cod_men: string | null; courier: string | null; fis: number; sobres: number }[];
  en_envio: number;
  sin_ficha: number;
  sin_pendientes: string[];
}

export interface LoteAjuste {
  lote: string;
  sobres: number;
  /** Del courier, que ya no están en ese lote: no se planillan. */
  ya_salieron: number;
}

/** Planilla de ciudades creada en el ERP: plan_ciu.prg la aplica en el SCO y le pone el número. */
export interface EnvioCiudad {
  id: number;
  cod_men: string;
  courier: string | null;
  transporta: string;
  num_guia: string;
  lote_aj: string;
  fis: number;
  sobres: number;
  creado_en: string;
  estado: EnvioLleva["estado"];
  /** La escribió el ERP, sin pasar por el SCO. */
  directo: boolean;
  planilla: string | null;
  sobres_fis: number | null;
  sobres_aj: number | null;
  omitidas: number | null;
  mensaje: string | null;
}

export interface CrearPlanillaCiudad {
  cod_men: string;
  transporta: string;
  num_guia: string;
  lote_aj: string;
  fis: string[];
}

/** Guía suelta que se agrega a una planilla de ciudades directa. */
export interface AjusteCiudad {
  serial: string;
  orden: string;
  cod_sec: string;
  entidad: string;
  ciudad: string;
  aviso: string | null;
}

export interface CrearPlanillaCiudadDirecta {
  cod_men: string;
  transporta: string;
  num_guia: string;
  sectores: { orden: string; cod_sec: string }[];
  ajustes: string[];
}

export interface ResultadoEnvioCiudades {
  correos: number;
  enviadas: string[];
  errores: { planilla: string; error: string }[];
}

export const gestionesApi = {
  fisCiudad: (fis: string) => api.get<FisCiudad>(`/gestiones/planillas/ciudades/fis/${encodeURIComponent(fis)}`),

  coberturaCourier: (cod_men: string) =>
    api.get<{ departamento: string; ciudades: string[] }[]>(`/gestiones/planillas/ciudades/cobertura/${encodeURIComponent(cod_men)}`),

  fisPorOrden: (cod_men: string, ordenes: string[], directa: boolean) =>
    api.post<FisPorOrden>("/gestiones/planillas/ciudades/por-orden", { cod_men, ordenes, directa }),

  sectorCiudad: (codigo: string) => api.get<FisCiudad>(`/gestiones/planillas/ciudades/sector/${encodeURIComponent(codigo)}`),

  ajusteCiudad: (codigo: string) => api.get<AjusteCiudad>(`/gestiones/planillas/ciudades/ajuste/${encodeURIComponent(codigo)}`),

  crearCiudadDirecta: (body: CrearPlanillaCiudadDirecta) => api.post<EnvioCiudad>("/gestiones/planillas/ciudades/directas", body),

  loteAjuste: (lote: string, cod_men: string) =>
    api.get<LoteAjuste>(`/gestiones/planillas/ciudades/lote-ajuste/${encodeURIComponent(lote)}`, { params: { cod_men } }),

  enviosCiudad: () => api.get<{ encendido: boolean; directa: "no" | "piloto" | "si"; envios: EnvioCiudad[] }>("/gestiones/planillas/ciudades/envios"),

  crearEnvioCiudad: (body: CrearPlanillaCiudad) => api.post<EnvioCiudad>("/gestiones/planillas/ciudades/envios", body),

  anularEnvioCiudad: (id: number) => api.post(`/gestiones/planillas/ciudades/envios/${id}/anular`),

  planillasCiudades: (fecha: string) =>
    api.get<{ configurado: boolean; planillas: PlanillaCiudad[] }>("/gestiones/planillas/ciudades", { params: { fecha } }),

  excelPlanillaCiudad: (planilla: string, fecha_envio: string) =>
    api.get(`/gestiones/planillas/ciudades/${encodeURIComponent(planilla)}/excel`, { params: { fecha_envio }, responseType: "blob" }),

  enviarPlanillasCiudades: (planillas: string[], reenviar: boolean, fecha_envio: string) =>
    api.post<ResultadoEnvioCiudades>("/gestiones/planillas/ciudades/enviar", { planillas, reenviar, fecha_envio }),

  list: (params?: {
    planilla?: string;
    cod_men?: string;
    estado?: string;
    cliente_id?: number;
    fecha_desde?: string;
    fecha_hasta?: string;
    limit?: number;
    offset?: number;
  }) => api.get<SerialGestion[]>("/gestiones/", { params }),

  get: (id: number) => api.get<SerialGestion>(`/gestiones/${id}`),

  patch: (id: number, data: Partial<SerialGestion>) =>
    api.patch<SerialGestion>(`/gestiones/${id}`, data),

  planillasResumen: (params?: {
    fecha_desde?: string;
    fecha_hasta?: string;
    cod_men?: string;
    planilla?: string;
    mensajero_id?: number;
  }) => api.get<PlanillaResumen[]>("/gestiones/planillas/resumen", { params }),

  vistaPreviaLleva: (body: { cod_men: string; sectores: string[]; ordenes?: string[]; directa?: boolean }) =>
    api.post<VistaPreviaLleva>("/gestiones/planillas/lleva/vista-previa", body),

  crearEnvioLleva: (body: { cod_men: string; sectores: string[]; ordenes?: string[]; quitar?: string[]; directa?: boolean }) =>
    api.post<EnvioLleva>("/gestiones/planillas/lleva/envios", body),

  enviosLleva: () => api.get<EnvioLleva[]>("/gestiones/planillas/lleva/envios"),

  aplicadorLleva: () => api.get<EstadoAplicador>("/gestiones/planillas/lleva/aplicador"),

  anularEnvioLleva: (id: number) => api.post(`/gestiones/planillas/lleva/envios/${id}/anular`),

  planillaSco: (planilla: string) =>
    api.get<PlanillaSco>(`/gestiones/planillas/${encodeURIComponent(planilla)}/sco`),

  estadisticasPlanilla: (planilla: string, cod_men?: string) =>
    api.get<EstadisticasPlanilla>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/estadisticas`,
      { params: cod_men ? { cod_men } : undefined }
    ),

  descargarExcelPlanillas: (params?: {
    fecha_desde?: string;
    fecha_hasta?: string;
    cod_men?: string;
    planilla?: string;
    mensajero_id?: number;
  }) => api.get("/gestiones/planillas/excel", { params, responseType: "blob" }),

  cambiarMensajero: (planilla: string, cod_men: string, mensajero_id?: number) =>
    api.patch<PlanillaActionResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/mensajero`,
      { cod_men, mensajero_id }
    ),

  cambiarPrecio: (planilla: string, precio_mensajero: number) =>
    api.patch<PlanillaActionResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/precio`,
      { precio_mensajero }
    ),

  bloquear: (planilla: string) =>
    api.post<PlanillaActionResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/bloquear`
    ),

  desbloquear: (planilla: string) =>
    api.delete<PlanillaActionResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/bloquear`
    ),

  bloquearRango: (data: BloquearRangoRequest) =>
    api.post<BloquearRangoResult>("/gestiones/planillas/bloquear-rango", data),

  marcarRevisada: (planilla: string) =>
    api.post<MarcarRevisadaResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/revisar`
    ),

  desmarcarRevisada: (planilla: string) =>
    api.delete<MarcarRevisadaResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/revisar`
    ),

  recalcular: (data: RecalcularRequest) =>
    api.post<RecalcularResult>("/gestiones/recalcular", data),

  bulkPatch: (items: BulkPatchItem[]) =>
    api.patch<BulkPatchResult>("/gestiones/bulk", { items }),

  precioCourier: (planilla: string, data: PrecioCourierRequest) =>
    api.post<PrecioCourierResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/precio-courier`,
      data
    ),

  ciudadesPlanilla: (planilla: string) =>
    api.get<CiudadGrupo[]>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/ciudades`
    ),

  precioCiudades: (planilla: string, data: PrecioCiudadesRequest) =>
    api.post<PrecioCiudadesResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/precio-ciudades`,
      data
    ),

  fixPreciosCero: (planilla: string) =>
    api.post<RecalcularResult>(
      `/gestiones/planillas/${encodeURIComponent(planilla)}/fix-precios-cero`
    ),
};
