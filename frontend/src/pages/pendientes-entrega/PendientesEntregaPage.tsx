import { Fragment, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AlertCircle, ChevronDown, ChevronRight, Download } from "lucide-react";
import {
  pendientesEntregaApi,
  type PendientesEntregaRow,
  type TipoPersonalPendientes,
} from "@/api/pendientesEntrega";
import { useAuthStore } from "@/store/authStore";
import { BotonEnviarTodos, BotonEnviarUno, CeldaSeguimiento, useContactos } from "./EnvioCorreos";

const TABS: { value: TipoPersonalPendientes; label: string }[] = [
  { value: "courier_externo", label: "Courier Externo" },
  { value: "mensajero", label: "Mensajeros" },
];

export function PendientesEntregaPage() {
  const [tipo, setTipo] = useState<TipoPersonalPendientes>("courier_externo");
  const [expandidos, setExpandidos] = useState<Set<string>>(new Set());
  const [expandidosMes, setExpandidosMes] = useState<Set<string>>(new Set());
  const [descargando, setDescargando] = useState<Record<string, boolean>>({});
  const [error, setError] = useState("");
  const [descargandoMes, setDescargandoMes] = useState<Record<string, boolean>>({});
  const [errorMensual, setErrorMensual] = useState("");
  const { role, pageKeys } = useAuthStore();
  const puedeEnviar = role === "administrador" || pageKeys.includes("pendientes_entrega_envio");
  const conEnvio = puedeEnviar && tipo === "courier_externo";
  const contactos = useContactos(tipo, conEnvio);

  const { data, isLoading, isError } = useQuery({
    queryKey: ["pendientes-entrega", tipo],
    queryFn: () => pendientesEntregaApi.resumen(tipo).then((r) => r.data),
  });

  const {
    data: dataMensual,
    isLoading: isLoadingMensual,
    isError: isErrorMensual,
  } = useQuery({
    queryKey: ["pendientes-entrega-mensual"],
    queryFn: () => pendientesEntregaApi.resumenMensual().then((r) => r.data),
  });

  function cambiarTab(nuevoTipo: TipoPersonalPendientes) {
    setTipo(nuevoTipo);
    setExpandidos(new Set());
    setError("");
  }

  function toggleExpandido(codMen: string) {
    setExpandidos((prev) => {
      const next = new Set(prev);
      if (next.has(codMen)) next.delete(codMen);
      else next.add(codMen);
      return next;
    });
  }

  function toggleExpandidoMes(anomes: string) {
    setExpandidosMes((prev) => {
      const next = new Set(prev);
      if (next.has(anomes)) next.delete(anomes);
      else next.add(anomes);
      return next;
    });
  }

  async function handleDescargar(codMen: string, nombre: string) {
    setDescargando((prev) => ({ ...prev, [codMen]: true }));
    setError("");
    try {
      const r = await pendientesEntregaApi.descargarExcel(codMen, tipo);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `pendientes_${codMen}_${nombre.replace(/\s+/g, "_")}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setError(msg ?? "Error al generar el archivo");
    } finally {
      setDescargando((prev) => ({ ...prev, [codMen]: false }));
    }
  }

  async function handleDescargarMes(anomes: string) {
    setDescargandoMes((prev) => ({ ...prev, [anomes]: true }));
    setErrorMensual("");
    try {
      const r = await pendientesEntregaApi.descargarExcelMensual(anomes);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `pendientes_${anomes.replace(".", "_")}.xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e: unknown) {
      const msg = (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
      setErrorMensual(msg ?? "Error al generar el archivo");
    } finally {
      setDescargandoMes((prev) => ({ ...prev, [anomes]: false }));
    }
  }

  const personas = data?.personas ?? [];
  // Con permiso de envío también se listan, en 0, los courier activos sin pendientes,
  // para poder registrarles los correos de seguimiento antes de que tengan pendientes.
  const enTabla: PendientesEntregaRow[] = conEnvio
    ? [
        ...personas,
        ...[...contactos.values()]
          .filter((c) => !personas.some((p) => p.cod_men === c.cod_men))
          .map((c) => ({
            cod_men: c.cod_men, nombre: c.nombre, email: null, tiene_email: false,
            pendientes: 0, desglose_mensual: [],
          })),
      ]
    : personas;
  const meses = dataMensual?.meses ?? [];

  return (
    <div>
      <div className="mb-6">
        <h1 className="text-xl font-semibold text-gray-900">Pendientes de Entrega</h1>
        <p className="text-sm text-gray-500 mt-0.5">
          {personas.length} con pendientes
          {data ? ` · desde ${data.corte_desde}` : ""}
        </p>
      </div>

      <div className="mb-6">
        <h2 className="text-sm font-semibold text-gray-900 mb-2">Total por mes</h2>
        {errorMensual && (
          <div className="mb-3 bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3">
            <AlertCircle size={18} className="text-red-500 flex-shrink-0 mt-0.5" />
            <p className="text-sm text-red-700">{errorMensual}</p>
          </div>
        )}
        {isLoadingMensual ? (
          <p className="text-sm text-gray-500">Cargando...</p>
        ) : isErrorMensual ? (
          <div className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3">
            <AlertCircle size={18} className="text-red-500 flex-shrink-0 mt-0.5" />
            <p className="text-sm text-red-700">
              Error al cargar los totales mensuales. Verifica la conexión a la base de datos.
            </p>
          </div>
        ) : meses.length === 0 ? (
          <p className="text-sm text-gray-500">No hay pendientes de entrega en este momento.</p>
        ) : (
          <div className="border border-gray-200 rounded-xl overflow-auto">
            <table className="min-w-full text-sm">
              <thead>
                <tr className="bg-gray-50 text-gray-500 text-xs">
                  <th className="text-left px-3 py-2 font-medium w-8"></th>
                  <th className="text-left px-3 py-2 font-medium">Mes</th>
                  <th className="text-right px-3 py-2 font-medium">Courier Externo</th>
                  <th className="text-right px-3 py-2 font-medium">Mensajeros</th>
                  <th className="text-right px-3 py-2 font-medium">Total</th>
                  <th className="text-right px-3 py-2 font-medium">Descargar</th>
                </tr>
              </thead>
              <tbody>
                {meses.map((m) => {
                  const abierto = expandidosMes.has(m.anomes);
                  return (
                    <Fragment key={m.anomes}>
                      <tr className="border-t border-gray-100">
                        <td className="px-3 py-2">
                          <button onClick={() => toggleExpandidoMes(m.anomes)} className="text-gray-400 hover:text-gray-700">
                            {abierto ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                          </button>
                        </td>
                        <td className="px-3 py-2 text-gray-900">{m.mes}</td>
                        <td className="px-3 py-2 text-right text-gray-600">{m.courier_externo}</td>
                        <td className="px-3 py-2 text-right text-gray-600">{m.mensajero}</td>
                        <td className="px-3 py-2 text-right font-medium text-gray-900">{m.total}</td>
                        <td className="px-3 py-2 text-right">
                          <button
                            onClick={() => handleDescargarMes(m.anomes)}
                            disabled={descargandoMes[m.anomes]}
                            className="inline-flex items-center gap-1.5 bg-primary hover:bg-primary-hover text-white px-3 py-1.5 rounded-lg text-xs font-medium transition-colors disabled:opacity-50"
                          >
                            <Download size={14} />
                            {descargandoMes[m.anomes] ? "Generando..." : "Excel"}
                          </button>
                        </td>
                      </tr>
                      {abierto && (
                        <tr className="border-t border-gray-100 bg-gray-50">
                          <td></td>
                          <td colSpan={conEnvio ? 6 : 5} className="px-3 py-2">
                            <table className="min-w-[240px] text-xs">
                              <thead>
                                <tr className="text-gray-500">
                                  <th className="text-left py-1 pr-4 font-medium">Planilla</th>
                                  <th className="text-right py-1 font-medium">Pendientes</th>
                                </tr>
                              </thead>
                              <tbody>
                                {m.planillas.map((p) => (
                                  <tr key={p.planilla} className="border-t border-gray-200">
                                    <td className="py-1 pr-4 text-gray-700">{p.planilla}</td>
                                    <td className="py-1 text-right text-gray-900">{p.pendientes}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      <div className="flex items-end justify-between gap-2 border-b border-gray-200 mb-4">
      <div className="flex gap-1">
        {TABS.map((t) => (
          <button
            key={t.value}
            onClick={() => cambiarTab(t.value)}
            className={`px-4 py-2 text-sm font-medium border-b-2 transition-colors ${
              tipo === t.value
                ? "border-primary text-primary"
                : "border-transparent text-gray-500 hover:text-gray-900"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      {conEnvio && <div className="pb-2"><BotonEnviarTodos tipo={tipo} /></div>}
      </div>

      {error && (
        <div className="mb-4 bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3">
          <AlertCircle size={18} className="text-red-500 flex-shrink-0 mt-0.5" />
          <p className="text-sm text-red-700">{error}</p>
        </div>
      )}

      {isLoading ? (
        <p className="text-sm text-gray-500">Cargando...</p>
      ) : isError ? (
        <div className="bg-red-50 border border-red-200 rounded-xl p-4 flex items-start gap-3">
          <AlertCircle size={18} className="text-red-500 flex-shrink-0 mt-0.5" />
          <p className="text-sm text-red-700">
            Error al cargar los pendientes. Verifica la conexión a la base de datos.
          </p>
        </div>
      ) : enTabla.length === 0 ? (
        <p className="text-sm text-gray-500">No hay pendientes de entrega en este momento.</p>
      ) : (
        <div className="border border-gray-200 rounded-xl overflow-auto">
          <table className="min-w-full text-sm">
            <thead>
              <tr className="bg-gray-50 text-gray-500 text-xs">
                <th className="text-left px-3 py-2 font-medium w-8"></th>
                <th className="text-left px-3 py-2 font-medium">Nombre</th>
                <th className="text-left px-3 py-2 font-medium">Código</th>
                <th className="text-left px-3 py-2 font-medium">Email</th>
                {conEnvio && <th className="text-left px-3 py-2 font-medium">Seguimiento</th>}
                <th className="text-right px-3 py-2 font-medium">Pendientes</th>
                <th className="text-right px-3 py-2 font-medium">Descargar</th>
              </tr>
            </thead>
            <tbody>
              {enTabla.map((p) => {
                const abierto = expandidos.has(p.cod_men);
                return (
                  <Fragment key={p.cod_men}>
                    <tr className="border-t border-gray-100">
                      <td className="px-3 py-2">
                        <button onClick={() => toggleExpandido(p.cod_men)} disabled={p.pendientes === 0}
                          className="text-gray-400 hover:text-gray-700 disabled:invisible">
                          {abierto ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
                        </button>
                      </td>
                      <td className="px-3 py-2 text-gray-900">{p.nombre}</td>
                      <td className="px-3 py-2 text-gray-600">{p.cod_men}</td>
                      <td className="px-3 py-2">
                        {p.tiene_email ? (
                          <span className="text-gray-600">{p.email}</span>
                        ) : p.pendientes === 0 ? (
                          <span className="text-gray-400">—</span>
                        ) : (
                          <span className="text-amber-600">⚠️ Sin email</span>
                        )}
                      </td>
                      {conEnvio && (
                        <td className="px-3 py-2">
                          <CeldaSeguimiento courier={contactos.get(p.cod_men)} tipo={tipo} />
                        </td>
                      )}
                      <td className="px-3 py-2 text-right font-medium text-gray-900">{p.pendientes}</td>
                      <td className="px-3 py-2 text-right whitespace-nowrap">
                        {conEnvio && (
                          <span className="mr-1.5">
                            <BotonEnviarUno tipo={tipo} codMen={p.cod_men} nombre={p.nombre}
                              sinContactos={!contactos.get(p.cod_men)?.contactos.length}
                              sinPendientes={p.pendientes === 0} />
                          </span>
                        )}
                        <button
                          onClick={() => handleDescargar(p.cod_men, p.nombre)}
                          disabled={descargando[p.cod_men] || p.pendientes === 0}
                          className="inline-flex items-center gap-1.5 bg-primary hover:bg-primary-hover text-white px-3 py-1.5 rounded-lg text-xs font-medium transition-colors disabled:opacity-50"
                        >
                          <Download size={14} />
                          {descargando[p.cod_men] ? "Generando..." : "Excel"}
                        </button>
                      </td>
                    </tr>
                    {abierto && (
                      <tr className="border-t border-gray-100 bg-gray-50">
                        <td></td>
                        <td colSpan={5} className="px-3 py-2">
                          <table className="min-w-[240px] text-xs">
                            <thead>
                              <tr className="text-gray-500">
                                <th className="text-left py-1 pr-4 font-medium">Mes</th>
                                <th className="text-right py-1 font-medium">Pendientes</th>
                              </tr>
                            </thead>
                            <tbody>
                              {p.desglose_mensual.map((d) => (
                                <tr key={d.mes} className="border-t border-gray-200">
                                  <td className="py-1 pr-4 text-gray-700">{d.mes}</td>
                                  <td className="py-1 text-right text-gray-900">{d.pendientes}</td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
