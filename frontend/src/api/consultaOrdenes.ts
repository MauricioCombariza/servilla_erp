import api from "./client";

export type FilaOrden = Record<string, string | number | null>;

export interface ConsultaOrdenesResultado {
  total: number; // guías encontradas (la vista previa trae solo las primeras)
  columnas: string[];
  filas: FilaOrden[];
}

export interface FiltroCliente {
  orden_desde: number;
  orden_hasta: number;
  cliente: string;
}

export const consultaOrdenesApi = {
  porCliente: (f: FiltroCliente) =>
    api.get<ConsultaOrdenesResultado>("/consulta-ordenes/por-cliente", { params: f }),
  porClienteExcel: (f: FiltroCliente) =>
    api.get("/consulta-ordenes/por-cliente/excel", { params: f, responseType: "blob" }),
  porNumero: (ordenes: string) =>
    api.post<ConsultaOrdenesResultado>("/consulta-ordenes/por-numero", { ordenes }),
  porNumeroExcel: (ordenes: string) =>
    api.post("/consulta-ordenes/por-numero/excel", { ordenes }, { responseType: "blob" }),
};
