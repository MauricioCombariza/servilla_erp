import api from "./client";
import type { DestinoPaquete } from "./tulas";

export interface PaqueteSinSector {
  serial: string;
  direccion: string | null;
}

export interface CargaDespachoResult {
  archivo: string;
  f_emi: string;
  total: number;
  creados: number;
  reemplazados: number;
  sin_sector: PaqueteSinSector[];
  devoluciones: number; // paquetes que no caen en ninguna zona
  no_encontrados_imile?: string[]; // base de solo seriales: guías que iMile no devolvió
}

/** Base que solo trae "Waybill No.": el backend la completa con iMile en segundo plano (202) */
export interface TareaCargaDespacho {
  tarea_id: string;
  archivo: string;
  f_emi: string;
  estado: "consultando_imile" | "sectorizando" | "listo" | "error";
  total_seriales: number;
  consultados: number;
  mensaje: string | null;
  resultado: CargaDespachoResult | null;
}

export function esTarea(d: CargaDespachoResult | TareaCargaDespacho): d is TareaCargaDespacho {
  return "tarea_id" in d;
}

/** detail del 400 cuando al Excel le faltan columnas */
export interface ColumnasFaltantes {
  mensaje: string;
  faltantes: string[];
  columnas_archivo: string[];
}

export interface PaqueteDespacho {
  serial: string;
  nombre: string | null;
  telefono: string | null;
  direccion: string | null;
  direccion_estandarizada: string | null;
  codigo_postal: string | null;
  localidad: string | null;
  zona: string | null;
  f_emi: string;
  estado: string;
  fecha_modificacion: string;
}

export const paquetesDespachoApi = {
  cargar: (file: File, fEmi: string, timeout?: number) => {
    const form = new FormData();
    form.append("file", file);
    form.append("f_emi", fEmi);
    return api.post<CargaDespachoResult | TareaCargaDespacho>("/paquetes-despacho/cargar", form, {
      headers: { "Content-Type": "multipart/form-data" },
      timeout,
    });
  },

  estadoCarga: (tareaId: string) =>
    api.get<TareaCargaDespacho>(`/paquetes-despacho/cargar/${encodeURIComponent(tareaId)}`),

  sinSector: (fEmi: string) =>
    api.get<PaqueteDespacho[]>("/paquetes-despacho/", { params: { f_emi: fEmi, solo_sin_sector: true } }),

  /** Excel de devoluciones del día (fuera de zona): serial, nombre, telefono, direccion, localidad */
  devolucionesExcel: (fEmi: string) =>
    api.get("/paquetes-despacho/devoluciones", { params: { f_emi: fEmi }, responseType: "blob" }),

  /** Sector (zona), dirección y localidad de un serial escaneado */
  destino: (serial: string) =>
    api.get<DestinoPaquete>(`/paquetes-despacho/destino/${encodeURIComponent(serial)}`),

  corregirDireccion: (serial: string, direccion: string) =>
    api.patch<PaqueteDespacho>(`/paquetes-despacho/${encodeURIComponent(serial)}/direccion`, { direccion }),
};
