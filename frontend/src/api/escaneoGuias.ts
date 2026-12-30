import axios from "axios";
import api from "./client";

export type Clase = "E" | "D";
export interface MotivoRetorno { clase: Clase; cod_mot: string; motivo: string }
export interface DatosEscaneo { clase: Clase; cod_mot: string; fecha: string; lote: string; cod_men: string }
export interface GuiaLeida {
  grupo: number;
  serial: string;
  orden: string;
  entidad: string;
  estado: string;
  motivo: string;
  lote: string;
  cod_men: string;
  avisos: string[];
}
export interface ResultadoArchivo {
  aplicado: boolean;
  grupo: number | null;
  guias: number;
  /** Imágenes en las que el escáner no leyó ningún código. */
  sin_codigo: number;
  repetidas: number;
  no_existen: string[];
  del_sco: string[];
  ya_cerradas: string[];
  sin_mensajero: string[];
}
export interface MovimientoEscaneo {
  grupo: number;
  creado_en: string;
  usuario: string | null;
  guias: number;
  serial: string;
  estado: string;
  motivo: string;
  lote: string;
  deshecho: boolean;
}

/** La guía ya estaba entregada o devuelta: se puede corregir a propósito. */
export const yaCerrada = (e: unknown) => axios.isAxiosError(e) && e.response?.headers["x-ya-cerrada"] === "1";

export const escaneoGuiasApi = {
  inicio: () => api.get<{ modo: "no" | "piloto" | "si"; motivos: MotivoRetorno[] }>("/escaneo-guias").then((r) => r.data),
  leer: (codigo: string, datos: DatosEscaneo, corregir = false) =>
    api.post<GuiaLeida>("/escaneo-guias/leer", { codigo, ...datos, corregir }).then((r) => r.data),
  archivo: (file: File, datos: DatosEscaneo, aplicar: boolean) => {
    const form = new FormData();
    Object.entries(datos).forEach(([k, v]) => form.append(k, v));
    form.append("aplicar", String(aplicar));
    form.append("file", file);
    return api.post<ResultadoArchivo>("/escaneo-guias/archivo", form, { headers: { "Content-Type": "multipart/form-data" } })
      .then((r) => r.data);
  },
  movimientos: () => api.get<MovimientoEscaneo[]>("/escaneo-guias/movimientos").then((r) => r.data),
  deshacer: (grupo: number) =>
    api.post<{ guias: number; omitidas: number; liquidadas: number }>(`/escaneo-guias/movimientos/${grupo}/deshacer`).then((r) => r.data),
};
