import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Download, Mail } from "lucide-react";
import { gestionesApi, type PlanillaCiudad } from "@/api/gestiones";
import { useAuthStore } from "@/store/authStore";

/** Hoy en Bogotá (AAAA-MM-DD). */
const hoy = () => new Date().toLocaleDateString("en-CA", { timeZone: "America/Bogota" });

function detalle(e: unknown, porDefecto: string): string {
  const d = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof d === "string" ? d : porDefecto;
}

const enviable = (p: PlanillaCiudad) => p.guias > 0 && p.destinatarios.length > 0;
const incompleta = (p: PlanillaCiudad) => p.guias < p.guias_sco;

/** Planillas de ciudades del día y su envío por correo al courier. Reemplaza planilla_ciudades.PRG. */
export function PlanillasCiudadesSection() {
  const { role, pageKeys } = useAuthStore();
  const puede = role === "administrador" || pageKeys.includes("planillas_ciudades_envio");
  const [fecha, setFecha] = useState(hoy);
  // La que ve el courier en el correo y en el Excel. Sigue al día de creación hasta que se cambie.
  const [fechaEnvio, setFechaEnvio] = useState(fecha);
  const [marcadas, setMarcadas] = useState<Set<string>>(new Set());
  const [errorExcel, setErrorExcel] = useState("");
  const qc = useQueryClient();

  const lista = useQuery({
    queryKey: ["planillas-ciudades", fecha],
    queryFn: () => gestionesApi.planillasCiudades(fecha).then((r) => r.data),
    enabled: puede && !!fecha,
  });
  const enviar = useMutation({
    mutationFn: (v: { planillas: string[]; reenviar: boolean; fechaEnvio: string }) =>
      gestionesApi.enviarPlanillasCiudades(v.planillas, v.reenviar, v.fechaEnvio).then((r) => r.data),
    onSuccess: () => setMarcadas(new Set()),
    onSettled: () => qc.invalidateQueries({ queryKey: ["planillas-ciudades"] }),
  });

  if (!puede) return null;
  const planillas = lista.data?.planillas ?? [];
  const elegidas = planillas.filter((p) => marcadas.has(p.planilla) && enviable(p));
  const pendientes = planillas.filter((p) => enviable(p) && !p.enviada_en && !incompleta(p));

  function alternar(num: string) {
    setMarcadas((prev) => {
      const next = new Set(prev);
      if (!next.delete(num)) next.add(num);
      return next;
    });
  }

  function confirmarEnvio() {
    const lineas = elegidas.map((p) => `${p.planilla} · ${p.courier} · ${p.guias} guías → ${p.destinatarios.join(", ")}`);
    const repetidas = elegidas.filter((p) => p.enviada_en).map((p) => p.planilla);
    const faltan = elegidas.filter(incompleta).map((p) => `${p.planilla} (${p.guias} de ${p.guias_sco})`);
    const avisos = [
      fechaEnvio !== fecha ? `La fecha de envío es distinta a la de creación (${fecha}).` : "",
      repetidas.length ? `Ya se habían enviado: ${repetidas.join(", ")}. Se enviarán otra vez.` : "",
      faltan.length ? `Con menos guías que en el SCO: ${faltan.join(", ")}.` : "",
    ].filter(Boolean);
    if (confirm([`¿Enviar estas planillas con fecha ${fechaEnvio}?`, ...lineas, ...avisos].join("\n\n")))
      enviar.mutate({ planillas: elegidas.map((p) => p.planilla), reenviar: repetidas.length > 0, fechaEnvio });
  }

  async function descargar(p: PlanillaCiudad) {
    setErrorExcel("");
    try {
      const r = await gestionesApi.excelPlanillaCiudad(p.planilla, fechaEnvio);
      const url = URL.createObjectURL(r.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${p.cod_men}_${p.planilla}_(${fechaEnvio.replace(/-/g, "")}).xlsx`;
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setErrorExcel(`No se pudo generar el Excel de la planilla ${p.planilla}`);
    }
  }

  return (
    <div className="bg-white rounded-xl border border-gray-200 p-4 mb-4">
      <div className="flex items-center justify-between gap-3 flex-wrap mb-2">
        <h2 className="text-sm font-semibold text-gray-900 flex items-center gap-2">
          <Mail size={16} /> Planillas de ciudades
        </h2>
        <div className="flex items-center gap-x-4 gap-y-2 flex-wrap">
          <label className="text-xs text-gray-600 flex items-center gap-2">
            Día de creación
            <input
              type="date" value={fecha} max={hoy()} disabled={enviar.isPending}
              onChange={(e) => {
                setFecha(e.target.value); setFechaEnvio(e.target.value); setMarcadas(new Set()); enviar.reset();
              }}
              className="border border-gray-300 rounded-lg px-3 py-1.5 text-sm"
            />
          </label>
          <label className="text-xs text-gray-600 flex items-center gap-2">
            Fecha de envío
            <input
              type="date" value={fechaEnvio} disabled={enviar.isPending}
              onChange={(e) => setFechaEnvio(e.target.value)}
              className={`border rounded-lg px-3 py-1.5 text-sm ${fechaEnvio === fecha ? "border-gray-300" : "border-amber-400 bg-amber-50"}`}
            />
          </label>
        </div>
      </div>
      <p className="text-xs text-gray-500 mb-3">
        Planillas creadas ese día para los courier. A cada uno le llega un correo con un Excel por planilla.
        La fecha de envío es la que sale en el correo y en el Excel; cámbiela si se despachan otro día. El correo sale
        de inmediato.
        Los correos de cada courier se editan en Pendientes Entrega, columna Seguimiento.
      </p>

      {lista.data && !lista.data.configurado && (
        <p className="mb-3 text-sm bg-red-50 text-red-700 rounded-lg p-3">
          El envío de correos no está configurado en el servidor.
        </p>
      )}
      {lista.isLoading ? (
        <p className="text-sm text-gray-500">Cargando…</p>
      ) : lista.isError ? (
        <p className="text-sm text-red-600">{detalle(lista.error, "No se pudieron cargar las planillas")}</p>
      ) : planillas.length === 0 ? (
        <p className="text-sm text-gray-500">
          No hay planillas de ciudades ese día. Una planilla recién hecha tarda unos 10 minutos en llegar del SCO.
        </p>
      ) : (
        <>
          <div className="border border-gray-200 rounded-lg overflow-auto mb-3">
            <table className="min-w-full text-xs">
              <thead>
                <tr className="bg-gray-50 text-gray-500 text-left">
                  <th className="px-3 py-2 w-8"></th>
                  <th className="px-3 py-2 font-medium">Planilla</th>
                  <th className="px-3 py-2 font-medium">Courier</th>
                  <th className="px-3 py-2 font-medium">Órdenes</th>
                  <th className="px-3 py-2 font-medium text-right">Guías</th>
                  <th className="px-3 py-2 font-medium">Destinatarios</th>
                  <th className="px-3 py-2 font-medium">Envío</th>
                  <th className="px-3 py-2"></th>
                </tr>
              </thead>
              <tbody>
                {planillas.map((p) => (
                  <tr key={p.planilla} className="border-t border-gray-100">
                    <td className="px-3 py-1.5">
                      <input
                        type="checkbox" aria-label={`Enviar la planilla ${p.planilla}`}
                        checked={marcadas.has(p.planilla)} disabled={!enviable(p) || enviar.isPending}
                        onChange={() => alternar(p.planilla)}
                      />
                    </td>
                    <td className="px-3 py-1.5 font-mono text-gray-900">{p.planilla}</td>
                    <td className="px-3 py-1.5">
                      {p.courier ?? <span className="text-amber-600">No está activo en Personal</span>}{" "}
                      <span className="text-gray-400">({p.cod_men})</span>
                    </td>
                    <td className="px-3 py-1.5 text-gray-600">{p.ordenes.join(", ")}</td>
                    <td className="px-3 py-1.5 text-right">
                      {p.guias}
                      {incompleta(p) && (
                        <span className="text-amber-600" title="Las demás no han llegado del SCO o ya están en otra planilla">
                          {" "}de {p.guias_sco}
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-1.5 text-gray-600">
                      {p.destinatarios.join(", ") || <span className="text-amber-600">Sin contactos</span>}
                    </td>
                    <td className="px-3 py-1.5">
                      {p.enviada_en ? (
                        <span className="text-green-700" title={p.enviada_a ?? undefined}>
                          Enviada el {new Date(p.enviada_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}
                          {p.enviada_con_fecha && p.enviada_con_fecha !== p.f_lleva && ` con fecha ${p.enviada_con_fecha}`}
                        </span>
                      ) : (
                        <span className="text-gray-400">Sin enviar</span>
                      )}
                    </td>
                    <td className="px-3 py-1.5 text-right">
                      <button
                        onClick={() => descargar(p)} disabled={p.guias === 0 || !fechaEnvio} title="Descargar el Excel"
                        className="text-gray-500 hover:text-primary disabled:opacity-30"
                      >
                        <Download size={15} />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="flex items-center gap-3">
            <button
              onClick={() => setMarcadas(new Set(pendientes.map((p) => p.planilla)))}
              disabled={pendientes.length === 0 || enviar.isPending}
              className="text-xs text-primary hover:underline disabled:opacity-40"
            >
              Marcar las que faltan por enviar ({pendientes.length})
            </button>
            <button
              onClick={confirmarEnvio}
              disabled={elegidas.length === 0 || !fechaEnvio || enviar.isPending || !lista.data?.configurado}
              className="ml-auto inline-flex items-center gap-1.5 bg-primary hover:bg-primary-hover text-white px-3 py-1.5 rounded-lg text-sm font-medium disabled:opacity-50"
            >
              <Mail size={15} /> {enviar.isPending ? "Enviando…" : `Enviar ${elegidas.length} planilla(s)`}
            </button>
          </div>
        </>
      )}

      {errorExcel && <p className="mt-2 text-sm text-red-600">{errorExcel}</p>}
      {enviar.isError && <p className="mt-2 text-sm text-red-600">{detalle(enviar.error, "Error al enviar")}</p>}
      {enviar.data && (
        <div className={`mt-3 rounded-lg p-3 text-sm ${enviar.data.errores.length ? "bg-amber-50 text-amber-800" : "bg-green-50 text-green-800"}`}>
          Planillas enviadas: <b>{enviar.data.enviadas.join(", ") || "ninguna"}</b>
          {enviar.data.errores.map((e) => <p key={e.planilla}>{e.planilla}: {e.error}</p>)}
        </div>
      )}
    </div>
  );
}
