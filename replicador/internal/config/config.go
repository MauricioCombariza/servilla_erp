// Package config lee la configuración del replicador (archivo JSON) y la URL de la base
// (variable REPLICADOR_DB_URL, nunca en el archivo).
package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"regexp"
	"strings"
	"time"

	"servilla/replicador/internal/destino"
	"servilla/replicador/internal/fuente"
	"servilla/replicador/internal/replica"
)

type Config struct {
	IntervaloMinutos int       `json:"intervalo_minutos"`
	Esquema          string    `json:"esquema"`
	Lote             int       `json:"lote"`
	Fuente           Fuente    `json:"fuente"`
	Archivos         []Archivo `json:"archivos"`
	// Puente de la planilla-lleva (opcional): sube los envíos del ERP al recurso del SCO con
	// escritura ([erp_lleva]) y trae resultados y latido. Ver internal/puente.
	Puente *Puente `json:"puente"`
	DBURL  string  `json:"-"`
}

type Puente struct {
	Recurso  string `json:"recurso"`  // recurso lógico de fuente.recursos (p. ej. "erp_lleva")
	Segundos int    `json:"segundos"` // cada cuánto; 0 = 30
	Esquema  string `json:"esquema"`  // "" = puente
	// Archivo con la llave de las órdenes nuevas (la misma del backend). "" = solo planillas.
	LlaveOrdenesArchivo string `json:"llave_ordenes_archivo"`
	LlaveOrdenes        string `json:"-"`
}

type Fuente struct {
	Tipo     string            `json:"tipo"` // "samba" o "local"
	Servidor string            `json:"servidor"`
	IP       string            `json:"ip"`
	Puerto   int               `json:"puerto"`
	Auth     string            `json:"auth"`
	Recursos map[string]string `json:"recursos"` // samba: recurso lógico → recurso del SCO; local: → carpeta
	Opciones []string          `json:"opciones"`
	// Segundos que smbclient espera cada respuesta del SCO (-t); 0 = 300
	TimeoutSegundos int `json:"timeout_segundos"`
}

type Archivo struct {
	Recurso string `json:"recurso"`
	Ruta    string `json:"ruta"`
	Tabla   string `json:"tabla"`
	Desde   *struct {
		Campo    string   `json:"campo"`
		Respaldo []string `json:"respaldo"` // fechas de respaldo si Campo está vacío (en orden)
		Fecha    string   `json:"fecha"`
	} `json:"desde"`
}

var nombreTabla = regexp.MustCompile(`^[a-z][a-z0-9_]{0,62}$`)

// Leer carga y valida la configuración.
func Leer(ruta string) (Config, error) {
	b, err := os.ReadFile(ruta)
	if err != nil {
		return Config{}, err
	}
	var c Config
	if err := json.Unmarshal(b, &c); err != nil {
		return Config{}, fmt.Errorf("%s: %w", ruta, err)
	}
	c.DBURL = os.Getenv("REPLICADOR_DB_URL")
	if c.DBURL == "" {
		return Config{}, errors.New("falta REPLICADOR_DB_URL")
	}
	if c.IntervaloMinutos <= 0 {
		c.IntervaloMinutos = 10
	}
	if c.Esquema == "" {
		c.Esquema = "legacy"
	}
	if c.Fuente.Tipo != "samba" && c.Fuente.Tipo != "local" {
		return Config{}, fmt.Errorf("fuente.tipo debe ser samba o local, no %q", c.Fuente.Tipo)
	}
	vistas := map[string]bool{}
	for _, a := range c.Archivos {
		if !nombreTabla.MatchString(a.Tabla) || vistas[a.Tabla] {
			return Config{}, fmt.Errorf("tabla inválida o repetida: %q", a.Tabla)
		}
		vistas[a.Tabla] = true
		if _, ok := c.Fuente.Recursos[a.Recurso]; !ok {
			return Config{}, fmt.Errorf("%s: recurso %q no está en fuente.recursos", a.Tabla, a.Recurso)
		}
		if a.Desde != nil {
			if _, err := time.Parse("2006-01-02", a.Desde.Fecha); err != nil {
				return Config{}, fmt.Errorf("%s: fecha del filtro: %w", a.Tabla, err)
			}
		}
	}
	if c.Puente != nil {
		if _, ok := c.Fuente.Recursos[c.Puente.Recurso]; !ok {
			return Config{}, fmt.Errorf("puente: recurso %q no está en fuente.recursos", c.Puente.Recurso)
		}
		if c.Puente.Segundos <= 0 {
			c.Puente.Segundos = 30
		}
		if ruta := c.Puente.LlaveOrdenesArchivo; ruta != "" {
			b, err := os.ReadFile(ruta)
			if err != nil {
				return Config{}, fmt.Errorf("puente: llave de las órdenes: %w", err)
			}
			if c.Puente.LlaveOrdenes = strings.TrimSpace(string(b)); len(c.Puente.LlaveOrdenes) < 32 {
				return Config{}, errors.New("puente: la llave de las órdenes debe tener al menos 32 caracteres")
			}
		}
	}
	if len(c.Archivos) == 0 {
		return Config{}, errors.New("no hay archivos para replicar")
	}
	return c, nil
}

// LaFuente arma la fuente configurada.
func (c Config) LaFuente() fuente.Fuente {
	if c.Fuente.Tipo == "local" {
		return fuente.Local{Carpetas: c.Fuente.Recursos}
	}
	return fuente.Samba{Servidor: c.Fuente.Servidor, IP: c.Fuente.IP, Puerto: c.Fuente.Puerto,
		Auth: c.Fuente.Auth, Recursos: c.Fuente.Recursos, Opciones: c.Fuente.Opciones,
		Timeout: time.Duration(c.Fuente.TimeoutSegundos) * time.Second}
}

// LosArchivos devuelve la lista para el replicador.
func (c Config) LosArchivos() []replica.Archivo {
	out := make([]replica.Archivo, 0, len(c.Archivos))
	for _, a := range c.Archivos {
		r := replica.Archivo{Recurso: a.Recurso, Ruta: a.Ruta, Tabla: a.Tabla}
		if a.Desde != nil {
			d, _ := time.Parse("2006-01-02", a.Desde.Fecha)
			r.Filtro = &destino.Filtro{Campo: a.Desde.Campo, Respaldo: a.Desde.Respaldo, Desde: d}
		}
		out = append(out, r)
	}
	return out
}
