import { useRef, useState } from "react";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { cajoneraApi, type GrupoPendiente, type Paso } from "@/api/cajonera";
import { errorDe } from "@/api/ingresoOrdenes";

const clave = (g: { orden: string; cod_sec: string }) => `${g.orden}|${g.cod_sec}`;
const n = (x: number) => x.toLocaleString("es-CO");
const guias = (x: number) => `${n(x)} ${x === 1 ? "guía" : "guías"}`;

interface Lectura { id: number; codigo: string; ok: boolean; texto: string }

/** Opción 1 del menú `plan` del SCO (Automática): con la pistola o desde la lista, un sector de una orden pasa a cajonera. */
export function CajoneraPage() {
  const qc = useQueryClient();
  const campo = useRef<HTMLInputElement>(null);
  const cola = useRef<Promise<void>>(Promise.resolve());
  const siguiente = useRef(1);
  const [lecturas, setLecturas] = useState<Lectura[]>([]);
  const [enCola, setEnCola] = useState(0);
  const [orden, setOrden] = useState("");
  const [buscada, setBuscada] = useState<number | null>(null);
  const [marcados, setMarcados] = useState<Set<string>>(new Set());
  const [aviso, setAviso] = useState<{ ok: boolean; texto: string } | null>(null);

  const lista = useQuery({
    queryKey: ["cajonera", buscada], queryFn: () => cajoneraApi.pendientes(buscada), refetchInterval: 60_000,
    placeholderData: keepPreviousData,
  });
  const modo = lista.data?.modo;
  const encendida = modo === "piloto" || modo === "si";
  const movimientos = useQuery({ queryKey: ["cajonera-movimientos"], queryFn: cajoneraApi.movimientos, enabled: encendida });
  const grupos = lista.data?.grupos ?? [];
  const elegidos = grupos.filter((g) => marcados.has(clave(g)) && !g.por_revisar);

  function refrescar() {
    qc.invalidateQueries({ queryKey: ["cajonera"] });
    qc.invalidateQueries({ queryKey: ["cajonera-movimientos"] });
  }
  const textoPaso = (p: Paso) => p.orden ? `Orden ${p.orden} · sector ${p.cod_sec || "sin sector"} · ${guias(p.guias)}` : `${guias(p.guias)} a cajonera`;

  // La pistola puede leer más rápido de lo que responde el servidor: se atienden en orden y ninguna se pierde
  function leer(codigo: string) {
    setEnCola((x) => x + 1);
    cola.current = cola.current.then(async () => {
      const id = siguiente.current++;
      let l: Lectura;
      try {
        l = { id, codigo, ok: true, texto: textoPaso(await cajoneraApi.leer(codigo)) };
        refrescar();
      } catch (e) {
        l = { id, codigo, ok: false, texto: errorDe(e, "No se pudo pasar. Lee otra vez.") };
      }
      setLecturas((v) => [l, ...v].slice(0, 50));
      setEnCola((x) => x - 1);
    });
  }

  const pasar = useMutation({
    mutationFn: (g: GrupoPendiente[]) => cajoneraApi.pasar(g.map(({ orden, cod_sec }) => ({ orden, cod_sec }))),
    onSuccess: (p) => { setAviso({ ok: true, texto: textoPaso(p) }); setMarcados(new Set()); },
    onError: (e) => setAviso({ ok: false, texto: errorDe(e, "No se pudo pasar a cajonera") }),
    onSettled: refrescar,
  });
  const deshacer = useMutation({
    mutationFn: (grupo: number) => cajoneraApi.deshacer(grupo),
    onSuccess: (r) => setAviso({ ok: true, texto: `${guias(r.guias)} salieron de cajonera.${r.omitidas ? ` ${n(r.omitidas)} ya habían cambiado y se quedaron como estaban.` : ""}` }),
    onError: (e) => setAviso({ ok: false, texto: errorDe(e, "No se pudo deshacer") }),
    onSettled: refrescar,
  });

  function alternar(k: string) {
    const s = new Set(marcados);
    if (!s.delete(k)) s.add(k);
    setMarcados(s);
  }

  const ultima = lecturas[0];
  const disponibles = grupos.filter((g) => !g.por_revisar);
  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold">Cajonera</h1>
        <p className="text-sm text-gray-500">Pasa a cajonera todas las guías de un sector de una orden.</p>
      </div>
      {lista.isError && <p className="text-sm text-red-700">{errorDe(lista.error, "No se pudo cargar la cajonera.")}</p>}
      {modo === "no" && (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          La cajonera todavía se carga en el SCO (menú plan, opción 1).
        </p>
      )}
      {modo === "piloto" && (
        <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
          Piloto: aquí solo están las órdenes ingresadas directo en el ERP. Las demás se siguen pasando en el SCO.
        </p>
      )}

      {encendida && (
        <>
          <section className="space-y-2 rounded-lg border bg-white p-4">
            <h2 className="font-semibold">Con la pistola</h2>
            <form onSubmit={(e) => {
              e.preventDefault();
              const codigo = campo.current?.value.trim();
              if (campo.current) campo.current.value = "";
              if (codigo) leer(codigo);
            }}>
              <label className="text-xs text-gray-600">Ficha de cajonera (FIS) o cualquier guía del sector
                <input ref={campo} autoFocus autoComplete="off" maxLength={40}
                  className="mt-1 block w-full max-w-md rounded border-2 border-primary px-3 py-2 font-mono text-lg" />
              </label>
            </form>
            {enCola > 0 && <p className="text-sm text-gray-600">Procesando {n(enCola)}…</p>}
            {ultima && (
              <p role="status" className={`rounded px-3 py-3 text-lg font-semibold ${ultima.ok ? "bg-green-100 text-green-900" : "bg-red-100 text-red-900"}`}>
                {!ultima.ok && <span className="font-mono">{ultima.codigo} · </span>}{ultima.texto}
              </p>
            )}
            {lecturas.length > 1 && (
              <ul className="max-h-40 overflow-auto text-sm">
                {lecturas.slice(1).map((l) => (
                  <li key={l.id} className={l.ok ? "text-gray-700" : "text-red-700"}><span className="font-mono">{l.codigo}</span> · {l.texto}</li>
                ))}
              </ul>
            )}
          </section>

          <section className="space-y-3 rounded-lg border bg-white p-4">
            <div className="flex flex-wrap items-end gap-3">
              <h2 className="mr-auto font-semibold">Por pasar</h2>
              <form className="flex items-end gap-2" onSubmit={(e) => { e.preventDefault(); setMarcados(new Set()); setBuscada(Number(orden) || null); }}>
                <label className="text-xs text-gray-600">Orden
                  <input value={orden} inputMode="numeric" maxLength={6} onChange={(e) => setOrden(e.target.value.replace(/\D/g, ""))}
                    className="block w-28 rounded border px-2 py-1.5 font-mono text-sm" />
                </label>
                <button type="submit" className="rounded border border-primary px-3 py-1.5 text-sm text-primary">Buscar</button>
              </form>
              <button type="button" disabled={!elegidos.length || pasar.isPending} onClick={() => pasar.mutate(elegidos)}
                className="rounded bg-primary px-4 py-1.5 text-sm text-white disabled:opacity-50">
                Pasar a cajonera ({guias(elegidos.reduce((t, g) => t + g.por_pasar, 0))})
              </button>
            </div>
            {aviso && <p role="status" className={`text-sm ${aviso.ok ? "text-green-800" : "text-red-700"}`}>{aviso.texto}</p>}
            <div className="max-h-[28rem] overflow-auto">
              <table className="min-w-full text-sm">
                <thead className="sticky top-0 bg-gray-50 text-left text-xs text-gray-600">
                  <tr>
                    <th className="px-2 py-1.5"><input type="checkbox" aria-label="Marcar todos"
                      checked={disponibles.length > 0 && disponibles.every((g) => marcados.has(clave(g)))}
                      onChange={(e) => setMarcados(new Set(e.target.checked ? disponibles.map(clave) : []))} /></th>
                    {["Orden", "Cliente", "Sector", "Por pasar", "Ya en cajonera", ""].map((c, i) => <th key={i} className="px-2 py-1.5 font-medium">{c}</th>)}
                  </tr>
                </thead>
                <tbody>
                  {grupos.map((g) => (
                    <tr key={clave(g)} className="border-t">
                      <td className="px-2 py-1"><input type="checkbox" aria-label={`Marcar orden ${g.orden}, sector ${g.cod_sec || "sin sector"}`}
                        disabled={g.por_revisar} checked={marcados.has(clave(g)) && !g.por_revisar} onChange={() => alternar(clave(g))} /></td>
                      <td className="px-2 py-1 font-mono">{g.orden}</td>
                      <td className="px-2 py-1">{g.entidad}</td>
                      <td className="px-2 py-1 font-mono">{g.cod_sec || "sin sector"}</td>
                      <td className="px-2 py-1">{n(g.por_pasar)}</td>
                      <td className="px-2 py-1 text-gray-500">{n(g.en_cajonera)}</td>
                      <td className="px-2 py-1 text-xs text-amber-800">{g.por_revisar && "Faltan devoluciones por revisar"}</td>
                    </tr>
                  ))}
                  {!lista.isFetching && grupos.length === 0 && (
                    <tr><td colSpan={7} className="px-2 py-3 text-center text-gray-500">
                      {buscada ? `La orden ${buscada} no tiene guías por pasar.` : "No hay guías por pasar en los últimos 60 días."}
                    </td></tr>
                  )}
                </tbody>
              </table>
            </div>
          </section>

          <section className="space-y-2 rounded-lg border bg-white p-4">
            <h2 className="font-semibold">Lo último que pasó</h2>
            <ul className="divide-y text-sm">
              {(movimientos.data ?? []).map((m) => (
                <li key={m.grupo} className="flex flex-wrap items-center gap-x-3 py-1.5">
                  <span className="text-gray-500">{new Date(m.creado_en).toLocaleString("es-CO", { dateStyle: "short", timeStyle: "short" })}</span>
                  <span>Orden {m.ordenes.join(", ")}</span>
                  <span className="font-mono">{m.sectores.length > 3 ? `${m.sectores.length} sectores` : m.sectores.map((s) => s || "sin sector").join(" · ")}</span>
                  <span>{guias(m.guias)}</span>
                  <span className="text-gray-500">{m.usuario}</span>
                  {m.deshecho ? <span className="text-gray-500">deshecho</span> : (
                    <button type="button" disabled={deshacer.isPending} className="text-red-700 underline disabled:opacity-50"
                      onClick={() => { if (confirm(`¿Sacar de cajonera ${guias(m.guias)}?`)) deshacer.mutate(m.grupo); }}>Deshacer</button>
                  )}
                </li>
              ))}
              {movimientos.data?.length === 0 && <li className="py-2 text-gray-500">Nada en los últimos tres días.</li>}
            </ul>
          </section>
        </>
      )}
    </div>
  );
}
