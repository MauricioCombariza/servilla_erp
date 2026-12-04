import api from "./client";

export type TipoPersonalPendientes = "courier_externo" | "mensajero";

export interface DesgloseMesRow {
  mes: string;
  pendientes: number;
}

export interface PendientesEntregaRow {
  cod_men: string;
  nombre: string;
  email: string | null;
  tiene_email: boolean;
  pendientes: number;
  desglose_mensual: DesgloseMesRow[];
}

export interface PendientesEntregaResumen {
  tipo_personal: TipoPersonalPendientes;
  corte_desde: string;
  personas: PendientesEntregaRow[];
}

export interface PlanillaMesRow {
  planilla: string;
  pendientes: number;
}

export interface ResumenMensualRow {
  anomes: string;
  mes: string;
  courier_externo: number;
  mensajero: number;
  total: number;
  planillas: PlanillaMesRow[];
}

export interface ResumenMensualResponse {
  corte_desde: string;
  meses: ResumenMensualRow[];
}

export interface ContactoSeguimiento {
  id: number;
  nombre: string | null;
  email: string;
}

export interface ContactosCourier {
  personal_id: number;
  cod_men: string;
  nombre: string;
  contactos: ContactoSeguimiento[];
}

export interface EnvioPreviewRow {
  cod_men: string;
  nombre: string;
  pendientes: number;
  destinatarios: string[];
  accion: "enviar" | "sin_contactos" | "sin_pendientes";
}

export interface EnvioPreview {
  configurado: boolean;
  remitente: string;
  /** Correos que saldrían: los courier con los mismos contactos van en uno solo. */
  correos: number;
  filas: EnvioPreviewRow[];
}

export interface EnvioResultado {
  enviados: number;
  couriers_enviados: number;
  omitidos_sin_contactos: number;
  omitidos_sin_pendientes: number;
  errores: { cod_men: string; nombre: string; error: string }[];
}

export const pendientesEntregaApi = {
  resumen: (tipo: TipoPersonalPendientes, diasCorte?: number) =>
    api.get<PendientesEntregaResumen>("/pendientes-entrega/resumen", {
      params: { tipo, dias_corte: diasCorte },
    }),

  resumenMensual: (diasCorte?: number) =>
    api.get<ResumenMensualResponse>("/pendientes-entrega/resumen-mensual", {
      params: { dias_corte: diasCorte },
    }),

  descargarExcel: (codigo: string, tipo: TipoPersonalPendientes, diasCorte?: number) =>
    api.get(`/pendientes-entrega/${codigo}/excel`, {
      params: { tipo, dias_corte: diasCorte },
      responseType: "blob",
    }),

  descargarExcelMensual: (anomes: string, diasCorte?: number) =>
    api.get(`/pendientes-entrega/excel-mensual`, {
      params: { anomes, dias_corte: diasCorte },
      responseType: "blob",
    }),

  contactos: (tipo: TipoPersonalPendientes) =>
    api.get<ContactosCourier[]>("/pendientes-entrega/contactos", { params: { tipo } }),

  agregarContacto: (personalId: number, email: string, nombre: string | null) =>
    api.post<ContactoSeguimiento>(`/pendientes-entrega/personal/${personalId}/contactos`, { email, nombre }),

  borrarContacto: (id: number) => api.delete(`/pendientes-entrega/contactos/${id}`),

  previewEnvio: (tipo: TipoPersonalPendientes) =>
    api.get<EnvioPreview>("/pendientes-entrega/envio/preview", { params: { tipo } }),

  enviar: (tipo: TipoPersonalPendientes, codigos?: string[]) =>
    api.post<EnvioResultado>("/pendientes-entrega/envio", { tipo, codigos }),
};
