import api from "./client";

export interface GuiaTiempoEntrega {
  serial: string;
  cod_men: string | null;
  mensajero: string | null;
  devoluciones: number | null; // null = tracking sin consultar
  reprogramaciones: number | null; // incluidas en devoluciones; descuentan 5 días
  fecha_inicial: string | null; // llegada a la estación (tracking) o escaneo en bodega
  fecha_entrega: string;
  horas_reales: number | null;
  horas_ajustadas: number | null;
  cumple: boolean | null; // null = falta el tracking
  cumple_24h: boolean | null; // null = pendiente: falta el tracking para saberlo
  alertas: AlertaTiempoEntrega[];
  // "bodega" = ≤ 2 días desde el escaneo en bodega, sin tracking o sin llegada en él
  fuente_inicio: "tracking" | "bodega" | null;
  zona: string | null; // del despacho sectorizado o, si no está, de la tula
}

export type AlertaTiempoEntrega = "sin_tracking" | "negativo" | "mas_7_dias" | "ajuste_al_piso";

export const ETIQUETA_ALERTA: Record<AlertaTiempoEntrega, string> = {
  sin_tracking: "Sin tracking",
  negativo: "Llegada posterior a la entrega",
  mas_7_dias: "Más de 7 días ajustados",
  ajuste_al_piso: "Descuentos mayores al tiempo real",
};

export interface ResumenTiempoEntrega {
  total: number;
  con_tracking: number;
  sin_tracking: number;
  medidas: number; // con tracking y sin datos imposibles: la base del %
  cumplen: number;
  porcentaje_cumple: number | null;
  promedio_horas_reales: number | null;
  promedio_horas_ajustadas: number | null;
  mediana_horas_reales: number | null;
  mediana_horas_ajustadas: number | null;
  p90_horas_reales: number | null;
  p90_horas_ajustadas: number | null;
  con_devoluciones: number;
  porcentaje_con_devoluciones: number | null;
  cumplen_sin_descuento: number;
  porcentaje_cumple_sin_descuento: number | null;
  sin_revisar_tracking: number; // ≤ 2 días desde la bodega: cumplen sin consultar el tracking
  alertas: Record<AlertaTiempoEntrega, number>;
  medidas_24h: number; // las medidas menos las pendientes de tracking
  cumplen_24h: number;
  porcentaje_cumple_24h: number | null;
  porcentaje_cumple_24h_sin_descuento: number | null;
  pendientes_24h: number;
}

export interface TiempoEntregaResponse {
  desde: string;
  hasta: string;
  ans_horas: number;
  ans_24_horas: number;
  meta_24_porcentaje: number; // % de guías que deben cumplir 24 h
  descuento_horas: number;
  descuento_reprogramacion_horas: number;
  resumen: ResumenTiempoEntrega;
  por_zona: ResumenZona[];
  guias: GuiaTiempoEntrega[];
}

export interface ResumenZona {
  zona: string; // "Sin zona" = la guía no está en despacho ni en tula
  total: number;
  medidas: number;
  cumplen: number;
  porcentaje_cumple: number | null;
  promedio_horas_reales: number | null;
  promedio_horas_ajustadas: number | null;
  p90_horas_ajustadas: number | null;
  con_devoluciones: number;
  sin_tracking: number;
  medidas_24h: number;
  cumplen_24h: number;
  porcentaje_cumple_24h: number | null;
  pendientes_24h: number;
}

export interface TrackingPendientes {
  pendientes: number; // > 24 h desde la bodega, sin tracking y con intentos disponibles
  activo: boolean;
}

export interface TrackingCorrida {
  en_curso: boolean;
  desde: string | null;
  hasta: string | null;
  iniciada: string | null;
  terminada: string | null;
  total: number;
  procesadas: number;
  guardadas: number;
  sin_tracking: number;
  errores: number;
  sin_consultar: number;
  detenida: string | null;
  primer_error: string | null;
}

export const tiempoEntregaApi = {
  listar: (desde: string, hasta: string) =>
    api.get<TiempoEntregaResponse>("/tiempo-entrega", { params: { desde, hasta } }),

  descargarExcel: (desde: string, hasta: string) =>
    api.get("/tiempo-entrega/excel", { params: { desde, hasta }, responseType: "blob" }),

  trackingPendientes: (desde: string, hasta: string) =>
    api.get<TrackingPendientes>("/tiempo-entrega/tracking/pendientes", { params: { desde, hasta } }),
  consultarTracking: (desde: string, hasta: string) =>
    api.post<TrackingCorrida>("/tiempo-entrega/tracking", null, { params: { desde, hasta } }),
  trackingEstado: () => api.get<TrackingCorrida>("/tiempo-entrega/tracking/estado"),
};
