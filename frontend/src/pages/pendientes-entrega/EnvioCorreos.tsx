import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Mail, Pencil, Trash2, X } from "lucide-react";
import {
  pendientesEntregaApi,
  type ContactosCourier,
  type EnvioPreviewRow,
  type EnvioResultado,
  type TipoPersonalPendientes,
} from "@/api/pendientesEntrega";

function detalleError(e: unknown, porDefecto: string): string {
  return (e as { response?: { data?: { detail?: string } } })?.response?.data?.detail ?? porDefecto;
}

/** Contactos de seguimiento de todos los courier del tipo, indexados por código. */
export function useContactos(tipo: TipoPersonalPendientes, habilitado: boolean) {
  const q = useQuery({
    queryKey: ["pendientes-contactos", tipo],
    queryFn: () => pendientesEntregaApi.contactos(tipo).then((r) => r.data),
    enabled: habilitado,
  });
  const porCodigo = new Map<string, ContactosCourier>((q.data ?? []).map((c) => [c.cod_men, c]));
  return porCodigo;
}

function Modal({ titulo, onClose, children }: { titulo: string; onClose: () => void; children: React.ReactNode }) {
  return (
    <div className="fixed inset-0 bg-black/40 flex items-center justify-center z-50 p-4">
      <div className="bg-white rounded-xl shadow-xl w-full max-w-2xl max-h-[85vh] flex flex-col">
        <div className="flex items-center justify-between px-5 py-3 border-b border-gray-200">
          <h3 className="text-sm font-semibold text-gray-900">{titulo}</h3>
          <button onClick={onClose} className="text-gray-400 hover:text-gray-700"><X size={18} /></button>
        </div>
        <div className="p-5 overflow-auto">{children}</div>
      </div>
    </div>
  );
}

// ── Celda "Seguimiento" + modal para editar contactos ─────────────────────────

export function CeldaSeguimiento({ courier, tipo }: { courier?: ContactosCourier; tipo: TipoPersonalPendientes }) {
  const [abierto, setAbierto] = useState(false);
  const contactos = courier?.contactos ?? [];
  return (
    <>
      <div className="flex items-center gap-1.5 flex-wrap">
        {contactos.length === 0 ? (
          <span className="text-amber-600 text-xs">Sin contactos</span>
        ) : (
          contactos.map((c) => (
            <span key={c.id} title={c.nombre ?? undefined} className="bg-gray-100 text-gray-700 px-2 py-0.5 rounded text-xs">
              {c.email}
            </span>
          ))
        )}
        {courier && (
          <button onClick={() => setAbierto(true)} title="Editar contactos de seguimiento" className="text-gray-400 hover:text-primary">
            <Pencil size={14} />
          </button>
        )}
      </div>
      {abierto && courier && <ModalContactos courier={courier} tipo={tipo} onClose={() => setAbierto(false)} />}
    </>
  );
}

function ModalContactos({ courier, tipo, onClose }: { courier: ContactosCourier; tipo: TipoPersonalPendientes; onClose: () => void }) {
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [nombre, setNombre] = useState("");
  const [error, setError] = useState("");
  const refrescar = () => qc.invalidateQueries({ queryKey: ["pendientes-contactos", tipo] });

  const agregar = useMutation({
    mutationFn: () => pendientesEntregaApi.agregarContacto(courier.personal_id, email.trim(), nombre.trim() || null),
    onSuccess: () => { setEmail(""); setNombre(""); setError(""); refrescar(); },
    onError: (e) => setError(detalleError(e, "No se pudo agregar el contacto")),
  });
  const borrar = useMutation({
    mutationFn: (id: number) => pendientesEntregaApi.borrarContacto(id),
    onSuccess: refrescar,
    onError: (e) => setError(detalleError(e, "No se pudo quitar el contacto")),
  });

  return (
    <Modal titulo={`Contactos de seguimiento · ${courier.nombre}`} onClose={onClose}>
      <p className="text-xs text-gray-500 mb-3">
        A estos correos llega el listado de pendientes de este courier. El email propio del courier no se usa.
      </p>
      <ul className="divide-y divide-gray-100 mb-4">
        {courier.contactos.length === 0 && <li className="py-2 text-sm text-gray-500">Aún no hay contactos.</li>}
        {courier.contactos.map((c) => (
          <li key={c.id} className="py-2 flex items-center justify-between text-sm">
            <span><span className="text-gray-900">{c.email}</span>{c.nombre && <span className="text-gray-500"> · {c.nombre}</span>}</span>
            <button onClick={() => borrar.mutate(c.id)} disabled={borrar.isPending} className="text-gray-400 hover:text-red-600" title="Quitar">
              <Trash2 size={15} />
            </button>
          </li>
        ))}
      </ul>
      <form
        onSubmit={(e) => { e.preventDefault(); if (email.trim()) agregar.mutate(); }}
        className="flex gap-2 flex-wrap"
      >
        <input type="email" required value={email} onChange={(e) => setEmail(e.target.value)} placeholder="correo@empresa.com"
          className="flex-1 min-w-[200px] px-3 py-1.5 border border-gray-300 rounded-lg text-sm" />
        <input value={nombre} onChange={(e) => setNombre(e.target.value)} placeholder="Nombre (opcional)"
          className="w-44 px-3 py-1.5 border border-gray-300 rounded-lg text-sm" />
        <button type="submit" disabled={agregar.isPending}
          className="bg-primary hover:bg-primary-hover text-white px-3 py-1.5 rounded-lg text-sm font-medium disabled:opacity-50">
          Agregar
        </button>
      </form>
      {error && <p className="text-sm text-red-600 mt-2">{error}</p>}
    </Modal>
  );
}

// ── Envío ─────────────────────────────────────────────────────────────────────

const ACCION_LABEL = {
  enviar: { texto: "Se envía", clase: "text-green-700" },
  sin_contactos: { texto: "Omitido: sin contactos", clase: "text-amber-600" },
  sin_pendientes: { texto: "Omitido: sin pendientes", clase: "text-gray-400" },
} as const;

function ResumenEnvio({ r }: { r: EnvioResultado }) {
  return (
    <div className={`rounded-lg p-3 text-sm ${r.errores.length ? "bg-amber-50 text-amber-800" : "bg-green-50 text-green-800"}`}>
      <p>
        Correos enviados: <b>{r.enviados}</b> ({r.couriers_enviados} courier) · Omitidos sin contactos: <b>{r.omitidos_sin_contactos}</b> · Sin pendientes:{" "}
        <b>{r.omitidos_sin_pendientes}</b>
      </p>
      {r.errores.length > 0 && (
        <ul className="mt-2 list-disc pl-5">
          {r.errores.map((e) => <li key={e.cod_men}>{e.nombre} ({e.cod_men}): {e.error}</li>)}
        </ul>
      )}
    </div>
  );
}

/** Correos que saldrían: los courier con exactamente los mismos contactos van en uno solo
 *  (misma regla que el backend: sin importar orden ni mayúsculas). */
function contarCorreos(filas: EnvioPreviewRow[]): number {
  return new Set(filas.map((f) => [...f.destinatarios].map((d) => d.toLowerCase()).sort().join("|"))).size;
}

/** Botón "Enviar correo a todos los courier": vista previa, elegir cuáles se envían y envío masivo. */
export function BotonEnviarTodos({ tipo }: { tipo: TipoPersonalPendientes }) {
  const [abierto, setAbierto] = useState(false);
  // Se guardan los NO elegidos: al abrir, todos los que se pueden enviar quedan marcados
  const [excluidos, setExcluidos] = useState<Set<string>>(new Set());
  const preview = useQuery({
    queryKey: ["pendientes-envio-preview", tipo],
    queryFn: () => pendientesEntregaApi.previewEnvio(tipo).then((r) => r.data),
    enabled: abierto,
    staleTime: 0,
  });
  const filas = preview.data?.filas ?? [];
  const enviables = filas.filter((f) => f.accion === "enviar");
  const elegidos = enviables.filter((f) => !excluidos.has(f.cod_men));
  const nCorreos = contarCorreos(elegidos);

  const envio = useMutation({
    mutationFn: (codigos: string[]) => pendientesEntregaApi.enviar(tipo, codigos).then((r) => r.data),
  });

  function alternar(cod: string) {
    setExcluidos((prev) => {
      const next = new Set(prev);
      if (next.has(cod)) next.delete(cod);
      else next.add(cod);
      return next;
    });
  }

  function abrir() {
    setExcluidos(new Set());
    setAbierto(true);
  }

  function cerrar() {
    if (envio.isPending) return;
    setAbierto(false);
    envio.reset();
  }

  return (
    <>
      <button
        onClick={abrir}
        className="inline-flex items-center gap-1.5 bg-primary hover:bg-primary-hover text-white px-3 py-1.5 rounded-lg text-sm font-medium"
      >
        <Mail size={15} /> Enviar correo a todos los courier
      </button>
      {abierto && (
        <Modal titulo="Enviar pendientes a los contactos de seguimiento" onClose={cerrar}>
          {preview.isLoading ? (
            <p className="text-sm text-gray-500">Calculando pendientes...</p>
          ) : preview.isError ? (
            <p className="text-sm text-red-600">{detalleError(preview.error, "No se pudo calcular el envío")}</p>
          ) : (
            <>
              {!preview.data?.configurado && (
                <p className="mb-3 text-sm bg-red-50 text-red-700 rounded-lg p-3">
                  El envío de correos no está configurado en el servidor (falta la contraseña de aplicación de{" "}
                  {preview.data?.remitente}).
                </p>
              )}
              <p className="text-sm text-gray-600 mb-3">
                Marca los courier a los que quieres enviar. Desde <b>{preview.data?.remitente}</b> se enviarán{" "}
                <b>{nCorreos}</b> correo(s) para <b>{elegidos.length}</b> de {enviables.length} courier, con el resumen
                por mes y el Excel de pendientes. Los courier que tienen los mismos contactos (por ejemplo, varios
                códigos de una misma empresa) van en un solo correo con un Excel por código.
              </p>
              {enviables.length > 0 && !envio.isSuccess && (
                <div className="flex gap-3 mb-2 text-xs">
                  <button onClick={() => setExcluidos(new Set())} disabled={envio.isPending}
                    className="text-primary hover:underline disabled:opacity-50">Marcar todos</button>
                  <button onClick={() => setExcluidos(new Set(enviables.map((f) => f.cod_men)))} disabled={envio.isPending}
                    className="text-primary hover:underline disabled:opacity-50">Desmarcar todos</button>
                </div>
              )}
              <div className="border border-gray-200 rounded-lg overflow-auto mb-4 max-h-[45vh]">
                <table className="min-w-full text-xs">
                  <thead>
                    <tr className="bg-gray-50 text-gray-500">
                      <th className="px-3 py-2 w-8"></th>
                      <th className="text-left px-3 py-2 font-medium">Courier</th>
                      <th className="text-right px-3 py-2 font-medium">Pendientes</th>
                      <th className="text-left px-3 py-2 font-medium">Destinatarios</th>
                      <th className="text-left px-3 py-2 font-medium">Estado</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filas.map((f) => {
                      const enviable = f.accion === "enviar";
                      const marcado = enviable && !excluidos.has(f.cod_men);
                      return (
                      <tr key={f.cod_men}
                        onClick={() => enviable && !envio.isPending && !envio.isSuccess && alternar(f.cod_men)}
                        className={`border-t border-gray-100 ${enviable ? "cursor-pointer hover:bg-gray-50" : ""} ${enviable && !marcado ? "opacity-50" : ""}`}>
                        <td className="px-3 py-1.5">
                          <input type="checkbox" checked={marcado} disabled={!enviable || envio.isPending || envio.isSuccess}
                            onChange={() => alternar(f.cod_men)} onClick={(e) => e.stopPropagation()} />
                        </td>
                        <td className="px-3 py-1.5 text-gray-900">{f.nombre} <span className="text-gray-400">({f.cod_men})</span></td>
                        <td className="px-3 py-1.5 text-right">{f.pendientes}</td>
                        <td className="px-3 py-1.5 text-gray-600">{f.destinatarios.join(", ") || "—"}</td>
                        <td className={`px-3 py-1.5 ${enviable && !marcado ? "text-gray-400" : ACCION_LABEL[f.accion].clase}`}>
                          {enviable && !marcado ? "No se envía" : ACCION_LABEL[f.accion].texto}
                        </td>
                      </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
              {envio.isSuccess ? (
                <ResumenEnvio r={envio.data} />
              ) : (
                <div className="flex items-center justify-end gap-2">
                  {envio.isError && (
                    <p className="text-sm text-red-600 mr-auto">{detalleError(envio.error, "Error al enviar")}</p>
                  )}
                  <button onClick={cerrar} disabled={envio.isPending} className="px-3 py-1.5 text-sm rounded-lg border border-gray-300 hover:bg-gray-50">
                    Cancelar
                  </button>
                  <button
                    onClick={() => envio.mutate(elegidos.map((f) => f.cod_men))}
                    disabled={envio.isPending || elegidos.length === 0 || !preview.data?.configurado}
                    className="inline-flex items-center gap-1.5 bg-primary hover:bg-primary-hover text-white px-3 py-1.5 rounded-lg text-sm font-medium disabled:opacity-50"
                  >
                    <Mail size={15} /> {envio.isPending ? "Enviando..." : `Enviar ${nCorreos} correo(s)`}
                  </button>
                </div>
              )}
            </>
          )}
        </Modal>
      )}
    </>
  );
}

/** Botón ✉️ por fila: envía solo a los contactos de ese courier. */
export function BotonEnviarUno({ tipo, codMen, nombre, sinContactos, sinPendientes = false }: {
  tipo: TipoPersonalPendientes; codMen: string; nombre: string; sinContactos: boolean; sinPendientes?: boolean;
}) {
  const [msg, setMsg] = useState<{ ok: boolean; texto: string } | null>(null);
  const envio = useMutation({
    mutationFn: () => pendientesEntregaApi.enviar(tipo, [codMen]).then((r) => r.data),
    onSuccess: (r) => setMsg(
      r.enviados ? { ok: true, texto: "Enviado" } : { ok: false, texto: r.errores[0]?.error ?? "No se envió" },
    ),
    onError: (e) => setMsg({ ok: false, texto: detalleError(e, "Error al enviar") }),
  });
  return (
    <span className="inline-flex items-center gap-1.5">
      {msg && <span className={`text-xs ${msg.ok ? "text-green-700" : "text-red-600"}`} title={msg.texto}>{msg.ok ? "✓ Enviado" : "✗ Error"}</span>}
      <button
        onClick={() => { if (confirm(`¿Enviar los pendientes de ${nombre} a sus contactos de seguimiento?`)) envio.mutate(); }}
        disabled={envio.isPending || sinContactos || sinPendientes}
        title={sinPendientes ? "No tiene pendientes" : sinContactos ? "Agrega primero un contacto de seguimiento" : "Enviar correo solo a este courier"}
        className="inline-flex items-center border border-gray-300 hover:bg-gray-50 text-gray-700 px-2 py-1.5 rounded-lg text-xs disabled:opacity-40"
      >
        <Mail size={14} />
      </button>
    </span>
  );
}
