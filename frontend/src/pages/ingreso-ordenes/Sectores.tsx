import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { errorDe, ingresoOrdenesApi } from "@/api/ingresoOrdenes";
import { input } from "./campos";

/** Corregir el sector de guías ya ingresadas en el ERP: las que entraron sin sector o la que se busque. */
export function Sectores({ ingreso, sectores }: { ingreso: number; sectores: string[] }) {
  const qc = useQueryClient();
  const [marcadas, setMarcadas] = useState<Set<number>>(new Set());
  const [sector, setSector] = useState("");
  const [texto, setTexto] = useState("");
  const [buscar, setBuscar] = useState("");
  const [hecho, setHecho] = useState("");
  const { data, isError, error, isLoading } = useQuery({
    queryKey: ["ingreso-ordenes-sectores", ingreso, buscar],
    queryFn: () => ingresoOrdenesApi.sectoresDe(ingreso, buscar),
    refetchOnWindowFocus: false, // cada consulta muestra direcciones y queda en la auditoría
    gcTime: 0,
  });
  const guias = data?.guias ?? [];
  const libres = guias.filter((g) => g.se_puede);
  const nuevo = sector.trim().toUpperCase();
  const existe = sectores.includes(nuevo);
  const cambiar = useMutation({
    mutationFn: () => ingresoOrdenesApi.cambiarSector(ingreso, [...marcadas], nuevo),
    onSuccess: () => {
      setHecho(`${marcadas.size.toLocaleString("es-CO")} ${marcadas.size === 1 ? "guía quedó" : "guías quedaron"} en ${nuevo}.`);
      setMarcadas(new Set());
      setSector("");
    },
    onSettled: () => {
      qc.invalidateQueries({ queryKey: ["ingreso-ordenes-sectores", ingreso] });
      qc.invalidateQueries({ queryKey: ["ingreso-ordenes-devoluciones", ingreso] });
      qc.invalidateQueries({ queryKey: ["ingreso-ordenes"] });
    },
  });
  const todas = libres.length > 0 && marcadas.size === libres.length;

  function marcar(n: number) {
    const s = new Set(marcadas);
    if (!s.delete(n)) s.add(n);
    setMarcadas(s);
    setHecho("");
  }

  function ver(q: string) {
    setBuscar(q);
    setMarcadas(new Set());
    setHecho("");
    cambiar.reset();
  }

  return (
    <div className="space-y-2">
      <form className="flex flex-wrap items-end gap-2 text-sm" onSubmit={(e) => { e.preventDefault(); ver(texto.trim()); }}>
        <label className="text-xs text-gray-600">Buscar otra guía (serial o número)
          <input className={`${input} block w-56 font-mono`} value={texto} maxLength={30} onChange={(e) => setTexto(e.target.value)} />
        </label>
        <button type="submit" disabled={!texto.trim()} className="rounded border border-primary px-3 py-1.5 text-primary disabled:opacity-50">Buscar</button>
        {buscar && <button type="button" onClick={() => { setTexto(""); ver(""); }} className="py-1.5 text-primary underline">Ver las que no tienen sector</button>}
      </form>
      {isLoading && <p className="text-sm text-gray-600">Cargando…</p>}
      {isError && <p className="text-sm text-red-700">{errorDe(error, "No se pudieron cargar las guías")}</p>}
      {hecho && <p role="status" className="text-sm text-green-800">{hecho}</p>}
      {data && (
        <>
          <p className="text-sm text-gray-700">
            {data.sin_sector > 0 ? `${data.sin_sector.toLocaleString("es-CO")} ${data.sin_sector === 1 ? "guía" : "guías"} de esta orden sin sector.` : "Todas las guías de esta orden tienen sector."}
            {!buscar && data.sin_sector > guias.length && ` Se muestran ${guias.length.toLocaleString("es-CO")}; las demás salen al ir corrigiendo.`}
          </p>
          {data.impresa && (
            <p className="rounded border border-amber-300 bg-amber-50 px-3 py-2 text-sm text-amber-800">
              Esta orden ya se imprimió. Si cambias un sector, vuelve a imprimirla: cambian la etiqueta y, si va por sector, la numeración.
            </p>
          )}
          {buscar && guias.length === 0 && <p className="text-sm text-gray-600">Esa guía no está en esta orden.</p>}
          {guias.length > 0 && (
            <>
              <form className="flex flex-wrap items-end gap-2 text-sm" onSubmit={(e) => { e.preventDefault(); cambiar.mutate(); }}>
                <label className="text-xs text-gray-600">Sector para las marcadas
                  <input className={`${input} block w-40 font-mono`} list={`sectores-${ingreso}`} value={sector} maxLength={10}
                    onChange={(e) => { setSector(e.target.value); setHecho(""); }} />
                  <datalist id={`sectores-${ingreso}`}>{sectores.map((s) => <option key={s} value={s} />)}</datalist>
                </label>
                <button type="submit" disabled={!marcadas.size || !existe || cambiar.isPending}
                  className="rounded bg-primary px-3 py-1.5 text-white disabled:opacity-50">Poner sector</button>
                <span className="py-1.5 text-gray-600">{marcadas.size.toLocaleString("es-CO")} marcadas</span>
                {nuevo && !existe && <span className="py-1.5 text-amber-800">Ese sector no existe.</span>}
              </form>
              {cambiar.isError && <p role="alert" className="text-sm text-red-700">{errorDe(cambiar.error, "No se pudo cambiar el sector")}</p>}
              <div className="max-h-96 overflow-auto rounded border bg-white">
                <table className="min-w-full text-xs">
                  <thead className="sticky top-0 bg-gray-50 text-left text-gray-600">
                    <tr>
                      <th className="px-2 py-1.5"><input type="checkbox" aria-label="Marcar todas" checked={todas} disabled={!libres.length}
                        onChange={() => { setMarcadas(todas ? new Set() : new Set(libres.map((g) => g.secuencia))); setHecho(""); }} /></th>
                      {["Guía", "Serial", "Ciudad", "Barrio", "Dirección", "Sector"].map((c) => (
                        <th key={c} className="whitespace-nowrap px-2 py-1.5 font-medium">{c}</th>))}
                    </tr>
                  </thead>
                  <tbody>
                    {guias.map((g) => (
                      <tr key={g.secuencia} className="border-t">
                        <td className="px-2 py-1"><input type="checkbox" aria-label={`Marcar la guía ${g.secuencia}`} disabled={!g.se_puede}
                          checked={marcadas.has(g.secuencia)} onChange={() => marcar(g.secuencia)} /></td>
                        <td className="px-2 py-1">{g.secuencia}</td>
                        <td className="px-2 py-1 font-mono">{g.serial}</td>
                        <td className="px-2 py-1">{g.ciudad}</td>
                        <td className="px-2 py-1">{g.barrio}</td>
                        <td className="px-2 py-1">{g.direccion}</td>
                        <td className="whitespace-pre px-2 py-1 font-mono">{g.sector || "sin sector"}
                          {!g.se_puede && <span className="font-sans text-gray-500"> · {g.sector.startsWith("*") ? "se cambia en devoluciones" : "ya no se puede cambiar"}</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
