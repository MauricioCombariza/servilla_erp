// Package puente lleva las planillas-lleva creadas en el ERP al SCO y trae su resultado
// (Ola 2, mientras el SCO sea el maestro de la cajonera).
//
// Cada ciclo (unos 30 s):
//  1. Sube cada envío nuevo de <esquema>.lleva_salida como llNNNNNN.txt al recurso [erp_lleva]
//     (/datos/guias/erp_lleva/). Primero lo marca como entregado (así el ERP ya no lo puede
//     anular); si la subida falla, lo desmarca. Nunca sube un envío que ya tenga .apl o .res allá:
//     plan_erp.prg lo aplicaría dos veces.
//  2. Copia cada llNNNNNN.res nuevo (resultado del aplicador) a <esquema>.lleva_resultado.
//  3. Copia vivo.txt (latido del aplicador) a <esquema>.latido; visto_en solo cambia si el
//     contenido cambió, así el reloj del SCO no importa.
//  4. Lo mismo con las órdenes nuevas (orNNNNNN, tablas orden_*), solo si hay llave. Ese contenido
//     trae datos personales: en Postgres está cifrado y se borra al llegar el resultado.
//  5. Y con el arrastre de esas órdenes (arNNNNNN, tablas arrastre_*), después de ellas: el
//     aplicador necesita la orden ya ingresada. Al terminar uno, se adelanta la réplica (AlTerminar).
//  6. Y con las planillas de ciudades (ciNNNNNN, tablas ciudad_*), sin cifrar: no traen datos personales.
//     Al llegar un resultado también se adelanta la réplica, para poder mandarla al courier.
//
// El replicador solo escribe en el esquema puente y en esa carpeta del SCO.
// Ver actualizacion_programa/docs/puente_planilla_lleva.md.
package puente

import (
	"context"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"

	"servilla/replicador/internal/fuente"
)

// Carpeta del SCO donde se dejan los envíos y se leen los resultados.
type Carpeta interface {
	Listar(ctx context.Context, patron string) ([]string, error) // nombres que cumplen el patrón (*)
	Leer(ctx context.Context, nombre string) ([]byte, error)
	Escribir(ctx context.Context, nombre string, datos []byte) error // atómico: temporal + renombrar
}

type Puente struct {
	Carpeta Carpeta
	Pool    *pgxpool.Pool
	Esquema string // "puente"
	// Llave de orden_salida.archivo_c. Vacía: no se llevan órdenes, solo planillas.
	LlaveOrdenes string
	// Se llama cuando llega el resultado de un arrastre o de una planilla de ciudades: adelanta la réplica.
	AlTerminar func()
	Log        *slog.Logger
}

type Resumen struct {
	Subidos, Resultados int
	OrdenesSubidas      int
	OrdenesResultados   int
	ArrastresSubidos    int
	ArrastresResultados int
	CiudadesSubidas     int
	CiudadesResultados  int
	Latido              string
}

// canal es un tipo de envío: su prefijo de archivo (2 letras) y sus dos tablas.
type canal struct {
	prefijo, salida, resultado string
	cifrado                    bool
}

var (
	canalLleva    = canal{"ll", "lleva_salida", "lleva_resultado", false}
	canalOrdenes  = canal{"or", "orden_salida", "orden_resultado", true}
	canalArrastre = canal{"ar", "arrastre_salida", "arrastre_resultado", true}
	canalCiudades = canal{"ci", "ciudad_salida", "ciudad_resultado", false}
)

func (c canal) base(id int) string { return fmt.Sprintf("%s%06d", c.prefijo, id) }

// id del envío al que pertenece un resultado (ll000123.res → 123).
func (c canal) id(nombre string) (int, bool) {
	m := nombreRes.FindStringSubmatch(strings.ToLower(nombre))
	if m == nil || m[1] != c.prefijo {
		return 0, false
	}
	id, err := strconv.Atoi(m[2])
	return id, err == nil
}

// FoxPro 2.6 Unix recorta a 8 letras los nombres de archivo que crea: con "lleva_123.res" el
// resultado del envío 123 caería en "lleva_12.res". Por eso llNNNNNN (2 + 6 dígitos).
var nombreRes = regexp.MustCompile(`^([a-z]{2})(\d{6})\.res$`)

// Nombre base de una planilla-lleva en el SCO: ll000123.
func Base(id int) string { return canalLleva.base(id) }

func (p Puente) t(tabla string) string {
	e := p.Esquema
	if e == "" {
		e = "puente"
	}
	return pgx.Identifier{e, tabla}.Sanitize()
}

// Ciclo hace una vuelta completa. Un error en un envío no detiene los demás.
func (p Puente) Ciclo(ctx context.Context) (Resumen, error) {
	var r Resumen
	n, err := p.subir(ctx, canalLleva)
	r.Subidos = n
	if err != nil {
		return r, err
	}
	if r.Resultados, err = p.resultados(ctx, canalLleva); err != nil {
		return r, err
	}
	p.ciudades(ctx, &r)
	if r.Latido, err = p.latido(ctx); err != nil || p.LlaveOrdenes == "" {
		return r, err
	}
	// De último: un problema con las órdenes no frena las planillas.
	if r.OrdenesSubidas, err = p.subir(ctx, canalOrdenes); err != nil {
		return r, fmt.Errorf("órdenes: %w", err)
	}
	if r.OrdenesResultados, err = p.resultados(ctx, canalOrdenes); err != nil {
		return r, fmt.Errorf("órdenes: %w", err)
	}
	if r.ArrastresSubidos, err = p.subir(ctx, canalArrastre); err != nil {
		return r, fmt.Errorf("arrastre: %w", err)
	}
	if r.ArrastresResultados, err = p.resultados(ctx, canalArrastre); err != nil {
		return r, fmt.Errorf("arrastre: %w", err)
	}
	if r.ArrastresResultados > 0 && p.AlTerminar != nil {
		p.AlTerminar()
	}
	return r, nil
}

// ciudades no devuelve el error: un problema aquí no frena las planillas-lleva ni las órdenes.
func (p Puente) ciudades(ctx context.Context, r *Resumen) {
	var err error
	if r.CiudadesSubidas, err = p.subir(ctx, canalCiudades); err == nil {
		r.CiudadesResultados, err = p.resultados(ctx, canalCiudades)
	}
	if err != nil && ctx.Err() == nil {
		p.Log.Error("puente: planillas de ciudades", "error", err)
	}
	if r.CiudadesResultados > 0 && p.AlTerminar != nil {
		p.AlTerminar()
	}
}

func (p Puente) subir(ctx context.Context, c canal) (int, error) {
	// La llave va como parámetro: nunca queda en el texto de la consulta ni en el log.
	col, cond, args := "convert_to(archivo, 'UTF8')", "", []any{}
	if c.cifrado {
		col, cond, args = "pgp_sym_decrypt_bytea(archivo_c, $1)", " AND archivo_c IS NOT NULL", []any{p.LlaveOrdenes}
	}
	filas, err := p.Pool.Query(ctx, "SELECT id, "+col+" FROM "+p.t(c.salida)+
		" WHERE entregado_en IS NULL"+cond+" ORDER BY id", args...)
	if err != nil {
		return 0, err
	}
	type envio struct {
		id      int
		archivo []byte
	}
	envios, err := pgx.CollectRows(filas, func(f pgx.CollectableRow) (envio, error) {
		var e envio
		return e, f.Scan(&e.id, &e.archivo)
	})
	if err != nil || len(envios) == 0 {
		return 0, err
	}
	subidos := 0
	for _, e := range envios {
		base := c.base(e.id)
		// Reclamarlo primero: desde aquí el ERP ya no lo anula.
		tag, err := p.Pool.Exec(ctx, "UPDATE "+p.t(c.salida)+
			" SET entregado_en = now() WHERE id = $1 AND entregado_en IS NULL", e.id)
		if err != nil {
			return subidos, err
		}
		if tag.RowsAffected() == 0 {
			continue // lo anularon entre la consulta y aquí
		}
		ya, err := p.Carpeta.Listar(ctx, base+".*")
		ya = sinTemporales(ya)
		if err == nil && len(ya) > 0 {
			p.Log.Warn("puente: el envío ya estaba en el SCO, no se vuelve a subir", "canal", c.prefijo, "id", e.id, "archivos", ya)
			continue
		}
		if err == nil {
			err = p.Carpeta.Escribir(ctx, base+".txt", e.archivo)
		}
		if err != nil {
			p.Log.Error("puente: no se pudo subir el envío", "canal", c.prefijo, "id", e.id, "error", err)
			_, _ = p.Pool.Exec(ctx, "UPDATE "+p.t(c.salida)+" SET entregado_en = NULL WHERE id = $1", e.id)
			continue
		}
		subidos++
		p.Log.Info("puente: envío subido al SCO", "canal", c.prefijo, "id", e.id)
	}
	return subidos, nil
}

func (p Puente) resultados(ctx context.Context, c canal) (int, error) {
	nombres, err := p.Carpeta.Listar(ctx, c.prefijo+"*.res")
	if err != nil {
		return 0, err
	}
	ids := map[int]string{}
	for _, n := range nombres {
		if id, ok := c.id(n); ok {
			ids[id] = n
		}
	}
	if len(ids) == 0 {
		return 0, nil
	}
	lista := make([]int, 0, len(ids))
	for id := range ids {
		lista = append(lista, id)
	}
	filas, err := p.Pool.Query(ctx, "SELECT id FROM "+p.t(c.resultado)+" WHERE id = ANY($1)", lista)
	if err != nil {
		return 0, err
	}
	vistos, err := pgx.CollectRows(filas, pgx.RowTo[int])
	if err != nil {
		return 0, err
	}
	for _, id := range vistos {
		delete(ids, id)
	}
	nuevos := 0
	for id, nombre := range ids {
		datos, err := p.Carpeta.Leer(ctx, nombre)
		if err != nil {
			p.Log.Error("puente: no se pudo leer el resultado", "archivo", nombre, "error", err)
			continue
		}
		linea := strings.TrimSpace(strings.SplitN(string(datos), "\n", 2)[0])
		tag, err := p.Pool.Exec(ctx, "INSERT INTO "+p.t(c.resultado)+" (id, linea) SELECT $1, $2"+
			" WHERE EXISTS (SELECT 1 FROM "+p.t(c.salida)+" WHERE id = $1) ON CONFLICT (id) DO NOTHING",
			id, linea)
		if err != nil {
			return nuevos, err
		}
		if tag.RowsAffected() > 0 {
			nuevos++
			p.Log.Info("puente: resultado del SCO", "canal", c.prefijo, "id", id, "linea", linea)
		}
	}
	return nuevos, nil
}

func (p Puente) latido(ctx context.Context) (string, error) {
	datos, err := p.Carpeta.Leer(ctx, "vivo.txt")
	if err != nil {
		return "", nil // aún no ha corrido el aplicador: el ERP lo muestra detenido
	}
	valor := strings.TrimSpace(string(datos))
	_, err = p.Pool.Exec(ctx, "INSERT INTO "+p.t("latido")+" AS l (clave, valor, visto_en, leido_en)"+
		" VALUES ('aplicador_lleva', $1, now(), now()) ON CONFLICT (clave) DO UPDATE SET"+
		" visto_en = CASE WHEN l.valor IS DISTINCT FROM excluded.valor THEN now() ELSE l.visto_en END,"+
		" valor = excluded.valor, leido_en = now()", valor)
	return valor, err
}

// sinTemporales quita los .tx_ que pudo dejar una subida a medias: esos se vuelven a subir.
func sinTemporales(nombres []string) []string {
	out := nombres[:0]
	for _, n := range nombres {
		if !strings.HasSuffix(strings.ToLower(n), ".tx_") {
			out = append(out, n)
		}
	}
	return out
}

// ── Carpetas ──────────────────────────────────────────────────────────────────────────────────

// Samba: la carpeta es un recurso del SCO por smbclient.
type Samba struct {
	S       fuente.Samba
	Recurso string
}

// "  ll000012.res     A       31  Thu Dec 10 16:38:17 2026"
var lineaLs = regexp.MustCompile(`^\s+(\S+)\s+[A-Z]*\s+\d+\s+\w{3} \w{3}\s+\d+ \d\d:\d\d:\d\d \d{4}\s*$`)

func (s Samba) Listar(ctx context.Context, patron string) ([]string, error) {
	out, err := s.S.Comando(ctx, s.Recurso, "ls "+fuente.Citar(patron))
	if err != nil {
		if strings.Contains(out, "NT_STATUS_NO_SUCH_FILE") {
			return nil, nil
		}
		return nil, err
	}
	var nombres []string
	for _, l := range strings.Split(out, "\n") {
		if m := lineaLs.FindStringSubmatch(l); m != nil && m[1] != "." && m[1] != ".." {
			nombres = append(nombres, m[1])
		}
	}
	return nombres, nil
}

func (s Samba) Leer(ctx context.Context, nombre string) ([]byte, error) {
	dir, err := os.MkdirTemp("", "puente-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(dir)
	local := filepath.Join(dir, "x")
	if _, err := s.S.Comando(ctx, s.Recurso, "get "+fuente.Citar(nombre)+" "+local); err != nil {
		return nil, err
	}
	return os.ReadFile(local)
}

func (s Samba) Escribir(ctx context.Context, nombre string, datos []byte) error {
	dir, err := os.MkdirTemp("", "puente-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	local := filepath.Join(dir, "x")
	if err := os.WriteFile(local, datos, 0o600); err != nil {
		return err
	}
	// Se sube con otra extensión y se renombra: plan_erp.prg solo toma *.txt completos.
	tmp := strings.TrimSuffix(nombre, filepath.Ext(nombre)) + ".tx_"
	if _, err := s.S.Comando(ctx, s.Recurso, "put "+local+" "+fuente.Citar(tmp)); err != nil {
		return err
	}
	if _, err := s.S.Comando(ctx, s.Recurso, "rename "+fuente.Citar(tmp)+" "+fuente.Citar(nombre)); err != nil {
		return fmt.Errorf("renombrar %s: %w", tmp, err)
	}
	return nil
}

// Local: una carpeta del disco (pruebas, o el recurso ya montado).
type Local struct{ Dir string }

func (l Local) Listar(_ context.Context, patron string) ([]string, error) {
	m, err := filepath.Glob(filepath.Join(l.Dir, patron))
	out := make([]string, 0, len(m))
	for _, x := range m {
		out = append(out, filepath.Base(x))
	}
	return out, err
}

func (l Local) Leer(_ context.Context, nombre string) ([]byte, error) {
	return os.ReadFile(filepath.Join(l.Dir, nombre))
}

func (l Local) Escribir(_ context.Context, nombre string, datos []byte) error {
	tmp := filepath.Join(l.Dir, strings.TrimSuffix(nombre, filepath.Ext(nombre))+".tx_")
	if err := os.WriteFile(tmp, datos, 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, filepath.Join(l.Dir, nombre))
}
