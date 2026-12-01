import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronDown, ChevronRight, Download, Loader2, MailSearch } from "lucide-react";
import { seguimientoApi, type RevisionCorreos } from "@/api/seguimiento";
import { ErrorBox, PRIORIDAD, QK, btnPrimario, btnSecundario, errorMsg } from "./comunes";

const fmtHora = (iso: string) =>
  new Date(iso).toLocaleString("es-CO", { dateStyle: "medium", timeStyle: "short" });

/** "Revisar mis correos": lee los buzones en el servidor, Gemini resume y propone tareas
 *  (llegan a la tabla de abajo) y los correos revisados quedan leídos. Solo su dueño lo ve. */
export function RevisionCorreosPanel() {
  const qc = useQueryClient();
  const [abierto, setAbierto] = useState(false);
  const [error, setError] = useState("");
  const { data: rev } = useQuery({
    queryKey: [QK, "revision-correos"],
    queryFn: () => seguimientoApi.ultimaRevisionCorreos().then((r) => r.data),
    refetchInterval: (q) => (q.state.data?.estado === "en_curso" ? 4000 : false),
  });

  // Al terminar una corrida: refrescar las propuestas y abrir el resumen
  const estadoPrevio = useRef<RevisionCorreos["estado"] | undefined>(undefined);
  useEffect(() => {
    if (estadoPrevio.current === "en_curso" && rev?.estado === "ok") {
      qc.invalidateQueries({ queryKey: [QK, "propuestas"] });
      setAbierto(true);
    }
    estadoPrevio.current = rev?.estado;
  }, [rev?.estado, qc]);

  const revisar = useMutation({
    mutationFn: () => seguimientoApi.revisarCorreos(),
    onSuccess: () => {
      setError("");
      qc.invalidateQueries({ queryKey: [QK, "revision-correos"] });
    },
    onError: (e) => setError(errorMsg(e, "No se pudo iniciar la revisión")),
  });
  const pdf = useMutation({
    mutationFn: async (r: RevisionCorreos) => {
      const res = await seguimientoApi.pdfRevisionCorreos(r.id);
      const url = URL.createObjectURL(res.data as Blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `resumen_correos_${r.analisis?.fecha ?? r.id}.pdf`;
      a.click();
      URL.revokeObjectURL(url);
    },
    onError: (e) => setError(errorMsg(e, "No se pudo descargar el PDF")),
  });

  const enCurso = rev?.estado === "en_curso" || revisar.isPending;
  const a = rev?.analisis;

  return (
    <div className="space-y-2 rounded-xl border border-gray-200 bg-white p-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="text-sm text-gray-600">
          {enCurso ? (
            <span className="flex items-center gap-2">
              <Loader2 size={16} className="animate-spin text-primary" />
              {rev?.paso ?? "Iniciando"}… (puede tardar unos minutos)
            </span>
          ) : rev ? (
            <button onClick={() => setAbierto(!abierto)} className="flex items-center gap-1 hover:text-gray-900">
              {abierto ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
              Última revisión: {fmtHora(rev.terminada_en ?? rev.created_at)}
              {rev.estado === "ok" && (
                <span className="text-gray-400">
                  · {rev.total_correos} correos ({rev.de_personas} de personas) · {rev.propuestas_creadas} propuestas nuevas
                  · {rev.marcados_leidos} marcados leídos
                </span>
              )}
              {rev.estado === "error" && <span className="text-red-600">· falló</span>}
            </button>
          ) : (
            "Lee tus buzones (empresarial y personal), los resume y propone tareas."
          )}
        </div>
        <div className="flex gap-2">
          {rev?.estado === "ok" && a && (
            <button onClick={() => pdf.mutate(rev)} disabled={pdf.isPending} className={btnSecundario}>
              <Download size={16} /> PDF
            </button>
          )}
          <button onClick={() => revisar.mutate()} disabled={enCurso} className={btnPrimario}>
            <MailSearch size={16} /> Revisar mis correos
          </button>
        </div>
      </div>
      <ErrorBox msg={error || (rev?.estado === "error" && !enCurso ? (rev.error ?? "Falló") : "")} />

      {abierto && rev?.estado === "ok" && a && (
        <div className="space-y-3 border-t border-gray-100 pt-3 text-sm">
          {rev.buzones && (
            <p className="text-xs text-gray-500">
              {rev.buzones.map((b) => `${b.buzon}: ${b.correos} (${b.de_personas} de personas)`).join(" · ")}
            </p>
          )}
          <Seccion titulo="Resumen" items={a.resumen} />
          {a.pendientes.length > 0 && (
            <div>
              <h4 className="mb-1 font-semibold text-gray-700">Pendientes</h4>
              <ul className="space-y-1">
                {a.pendientes.map((p, i) => (
                  <li key={i} className="flex gap-2">
                    <span className={`h-fit shrink-0 rounded px-1.5 text-xs ${PRIORIDAD[p.prioridad]?.clases ?? ""}`}>
                      {PRIORIDAD[p.prioridad]?.label ?? p.prioridad}
                    </span>
                    <span>
                      <b>{p.tema}:</b> {p.accion}
                      {p.fecha && <span className="text-gray-500"> · {p.fecha}</span>}
                      {p.origen && <span className="text-xs text-gray-400"> · {p.origen}</span>}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {a.responder.length > 0 && (
            <div>
              <h4 className="mb-1 font-semibold text-gray-700">Por responder</h4>
              <ul className="list-disc space-y-0.5 pl-5">
                {a.responder.map((r, i) => (
                  <li key={i}>
                    <b>{r.a}</b> — {r.asunto} <span className="text-gray-500">({r.motivo})</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <Seccion titulo="Personales" items={a.personales} />
          <Seccion titulo="Informativos" items={a.informativos} gris />
        </div>
      )}
    </div>
  );
}

function Seccion({ titulo, items, gris }: { titulo: string; items: string[]; gris?: boolean }) {
  if (!items.length) return null;
  return (
    <div>
      <h4 className="mb-1 font-semibold text-gray-700">{titulo}</h4>
      <ul className={`list-disc space-y-0.5 pl-5 ${gris ? "text-gray-500" : ""}`}>
        {items.map((t, i) => (
          <li key={i}>{t}</li>
        ))}
      </ul>
    </div>
  );
}
