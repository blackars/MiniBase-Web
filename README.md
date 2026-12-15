# MiniBase Web — v2.0

Inventario en la nube para colecciones de miniaturas, diseñado desde el inicio como
**base de datos central para sistemas de IA**: un Dungeon Master agéntico que narra con
inventario real, reconocimiento visual por webcam y tablero proyectado con máquina de estados.

v2.0 web de [MINIBASE v1.0.0](../MINIBASE) (app desktop Python + Tkinter + SQLite, solo local).
Esta versión conserva el modelo de datos de v1 y lo lleva a la nube con un esquema
Postgres preparado para IA, visión por computador y juego de mesa proyectado.

## Qué es y qué alcance tiene

MiniBase Web es la colección viva del usuario: cada miniatura guarda datos físicos,
fotos multi-vista, lore narrativo, perfil RPG y trazabilidad de importación. Todo el
sistema está construido para que esos datos **alimenten modelos y agentes de IA**:

- **DM agéntico**: la API expone el inventario como herramientas (`list_miniatures`,
  `search_semantic`, `get_dataset`, `spawn_scenario`) vía `GET /api/openapi_mcp.json`,
  para que un narrador automático use solo miniaturas que existen de verdad.
- **Búsqueda híbrida real** (`GET /api/agent/search`, MB-1): texto normalizado
  (sin tildes) sobre nombre/slug/aliases/lore + vector coseno pgvector
  (`match_miniatures`, migración `011_search.sql`), fusionados con RRF y
  aislados por la colección del usuario autenticado (401 sin bearer). Sin
  embeddings degrada a solo texto (`mode="text"`, `degraded=true`). Detalle
  en la sección «Búsqueda híbrida» más abajo.
- **Dataset para visión por computador**: `GET /api/minis/{id}/dataset` devuelve
  multi-vista + `phash` + embedding por miniatura; el endpoint `POST /vision/match`
  (roadmap) reconocerá minis desde la webcam del tablero.
- **Tablero proyectado**: `table_state` (`phase`, `grid_visible`, `tokens`) es la
  máquina de estados que el proyector lee; la rejilla solo se dibuja en fase
  `movement`, a tamaño físico real calibrado.
- **Agente de completitud**: `missing_fields` + `surveys` + `agent_tasks` detectan
  datos faltantes y los convierten en preguntas editables en el Inbox.

## Capturas

> Placeholder: las capturas web aún no se toman. Guarda cada PNG en `screenshots/`
> con el nombre indicado y aparecerá aquí automáticamente.

### Catálogo

> Placeholder: `screenshots/web-catalogo.png` — grid oscuro, buscador con debounce,
> filtros por tipo y chips de tags con conteos.

![Catálogo](screenshots/web-catalogo.png)

### Detalle de miniatura

> Placeholder: `screenshots/web-detalle.png` — galería Cloudinary por vistas,
> lore, barra de completitud y portada.

![Detalle](screenshots/web-detalle.png)

### Importación desde Excel

> Placeholder: `screenshots/web-imports.png` — subida única, preview de columnas,
> mapeo ES/EN y reporte nuevas/actualizadas/idénticas/versiones.

![Importación](screenshots/web-imports.png)

### Inbox de completitud

> Placeholder: `screenshots/web-inbox.png` — faltantes por campo con edición inline.

![Inbox](screenshots/web-inbox.png)

### Escenarios

> Placeholder: `screenshots/web-escenarios.png` — ficha, partes, editor tile,
> montajes con PNG combinado, iluminación y audio.

![Escenarios](screenshots/web-escenarios.png)

### Proyector

> Placeholder: `screenshots/web-proyector.png` — imagen + rejilla a tamaño real,
> segunda pantalla y tecla G.

![Proyector](screenshots/web-proyector.png)

### v1 desktop (referencia histórica)

![v1 home](screenshots/home_screen.png)

## Stack técnico

| Capa | Tecnología | Notas |
|---|---|---|
| Frontend | Next.js 14 App Router + TypeScript + Tailwind, dark | `web/`, despliegue Vercel |
| Backend | FastAPI + Pydantic + Pandas/OpenPyXL | `api/`, despliegue Render/Fly |
| Base de datos | Supabase Postgres 15 + Auth + RLS + pgvector | Esquema en `supabase/migrations/` |
| Fotos (caliente) | Cloudinary, upload firmado, derivados WebP 800px + thumb 200px, EXIF strip | Ruta `minibase/{user}/{collection}/{slug}/{view}` |
| Respaldo (frío) | `backups/` en este repo (Excel + CSV cada 3 días) + Drive/R2 opcional | Ver Backups |
| Auth | Supabase Auth email+password, cada colección exige login, RLS por `auth.uid()` | Registro bloqueado en UI |

Todo gratuito en tier free. Sin `.env` commiteado: `api/.env` y `web/.env.local`
están en `.gitignore`; los ejemplos están en `api/.env.example` y `web/.env.example`.

## Modelo de datos

`users > collections > miniatures (type: mini|scenery|token|tile|prop, quantity,
slug, completeness_score, embedding vector(512)) > visual_metadata > images
(cloudinary_public_id, secure_url, backup_url, phash, 13 vistas canónicas) >
tags + miniature_tags > lore > rpg_profile (stats JSONB, movement, range) >
gameplay_usage > data_sources + imports > missing_fields > surveys >
agent_tasks > table_state` + módulos `scn_*` (escenarios) + `keepalive_heartbeat`
+ **universos/facciones (MB-4, migración `012`)**: `collections > universes >
factions (parent_faction_id opcional)` enlazadas a minis por
`miniature_universes` / `miniature_factions` (`source`, `confidence`; en
facciones también `role`). Los **tags siguen existiendo para temáticas**
(Fantasy, Sci-Fi…): ya **no** son la forma de guardar universo/facción.

- `external_key` (de `code_or_reference`) = identidad estable entre importaciones;
  `row_hash` (sha256) detecta filas idénticas para no reescribir.
- Mismo nombre con datos distintos genera versiones `slug-v2`, `slug-v3` en vez de
  perderse como "duplicado".
- 13 vistas canónicas: `frontal, black_background, white_background, lateral_1/2,
  back_view, top_view, bottom_view, close_up, isometric, model_3d, video_gif, other`.

## Funcionalidades

- **Catálogo**: grid oscuro, búsqueda con debounce, paginación 24/50/100, filtros
  por tipo, 11 campos (color, bioforma, material, medidas, diseñador…) y tags en
  lógica O, con facetas y conteos (`/facets/tags`, `/facets/fields`).
- **CRUD + fotos por roles**: `photo` entrena (badge `CV-ready` con 3+ vistas),
  `render_3d`/`concept_art`/`paint_reference` son referencia y no entrenan.
- **Importación Excel**: subida única directa a Postgres (pooler 6543, 1 transacción,
  ~3 s por 500 filas), upsert idempotente por slug, lo entrante no-vacío pisa.
- **Inbox**: miles de `missing_fields` listados por campo, edición inline que
  actualiza mini + completitud + cierra el faltante.
- **Escenarios** (`/escenarios`): ficha, partes con fotos, editor tile por canvas,
  montajes (búsqueda en tu base + PNG combinado vía Pillow a Cloudinary),
  iluminación con payload de proyector, audio por URLs, covers automáticos.
- **Proyector** (`/proyector`): overlay de rejilla a tamaño físico real (calibración
  por ancho de monitor, 96 dpi estimado hasta calibrar), zoom solo a imagen,
  arrastre, tecla G, ventana pop sincronizada por localStorage para 2do monitor.
  La fase/rejilla/tokens vienen de `GET /api/table/state` por polling (~1,5 s,
  MB-3); localStorage queda solo para la calibración y la ventana pop.
- **Keepalive + backups automáticos** (GitHub Actions, ver abajo).

## Estructura del repo

```text
MiniBase-Web/
├── web/                 # Next.js 14 (app/, lib/, public/)
├── api/                 # FastAPI (main.py, routers/, services/, scripts/)
│   └── scripts/         # keepalive.py, export_backup.py, bulk_upsert_excel.py, ...
├── supabase/migrations/ # 001_init … 013_table_state_v2 (aplicar en orden en SQL Editor)
├── backups/             # Excel + CSV + manifest.json (generado por Actions)
├── .github/workflows/   # keepalive.yml (a diario), backup-excel.yml (cada 3 días)
├── src/                 # v1 desktop congelada (referencia + migración SQLite)
├── screenshots/         # capturas v1 + placeholders web
├── docs/PROGRESS.md     # checklist por módulo
├── dev_dairy.md         # diario de sesiones
├── 00_SYSTEM_PROMPT.md  # pack anti-pérdida de contexto + prompts P1–P5
└── template.xlsx        # plantilla de importación
```

## Puesta en marcha local

Requisitos: Python 3.11+, Node 18+, proyecto Supabase Free, cuenta Cloudinary.

1. Claves (nunca commitear):
   - Copia `api/.env.example` → `api/.env`: `SUPABASE_URL`, `SUPABASE_SECRET_KEY`
     (`sb_secret_…`, solo servidor), Cloudinary, opcional `SUPABASE_DB_PASSWORD`
     (pooler, para cargas masivas) y `CORS_ORIGINS`.
   - Copia `web/.env.example` → `web/.env.local`: `NEXT_PUBLIC_SUPABASE_URL`,
     `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` (`sb_publishable_…`), `NEXT_PUBLIC_API_URL`.
2. Migraciones en Supabase → SQL Editor, en orden: `001_init.sql`,
   `002_enable_rls.sql`, `003_paquete_editor.sql`, `004_bulk_keys.sql`,
   `005_token_scenery.sql` (o `005_scenarios_fase1.sql` según rama),
   `006_scenario_grid.sql`, `007_scenarios_modulos.sql`, `008_keepalive.sql`,
   `009_campos_ia.sql`, `010_embeddings.sql`, `011_search.sql`, `012_universes_factions.sql`,
   `013_table_state_v2.sql`.
3. Bootstrap (crea usuario auth + `public.users` + `Mi colección`):
   `python api/scripts/bootstrap_supabase.py tu@email.com`
4. Carga masiva del Excel real: `python api/scripts/bulk_upsert_excel.py archivo.xlsx`
   (`--dry-run` primero, `--sheet` si aplica).
5. Encender: `api_INICIAR.bat` (API :8000, sin `--reload`: cada cambio de código
   exige reiniciar) y `web_INICIAR.bat` (web :3000).
6. Verificar: `http://127.0.0.1:8000/health` → `{"ok":true}`;
   Swagger en `http://127.0.0.1:8000/docs`.

## Backups y anti-pausa (GitHub Actions)

Supabase Free pausa el proyecto tras ~7 días sin actividad; además los datos no
pueden vivir solo en la nube sin clon consultable. Dos workflows lo resuelven:

- **keepalive** (`keepalive.yml`, a diario): `api/scripts/keepalive.py` hace 2
  `SELECT` + `upsert` al heartbeat. Supabase recomienda actividad diaria para no
  pausar proyectos Free. Requiere secrets `SUPABASE_URL`, `SUPABASE_SECRET_KEY`.
- **backup-excel** (`backup-excel.yml`, cada 3 días): `api/scripts/export_backup.py`
  exporta las 17 tablas a `backups/MiniBase_YYYY-MM-DD.xlsx` (multi-hoja + `_INDICE`),
  `backups/MiniBase_latest.xlsx` (link estable), `backups/csv/<tabla>.csv` y
  `backups/manifest.json`, y lo commitea como `minibase-backup-bot`.
  El xlsx se previsualiza en la web de GitHub; los CSV se importan a Google Sheets
  (`Archivo > Importar`) o en vivo con
  `=IMPORTDATA("https://raw.githubusercontent.com/<user>/MiniBase-Web/main/backups/csv/miniatures.csv")`.
  `miniatures.embedding` se excluye a propósito (vector 512).

Nota: si el repo es público, los backups son públicos. Para datos sensibles usa
repo privado o la variante Drive con service account.

## API (resumen)

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/minis` | Lista con `q, type, tag/tags, universe_id, faction_id, page, page_size` + 11 filtros |
| POST / PUT / DELETE | `/api/minis`, `/api/minis/{id}` | CRUD (JWT requerido, 401 sin login, 403 si no es tuya) |
| GET | `/api/minis/facets/tags`, `/api/minis/facets/fields` | Facetas con conteos |
| GET/POST, GET/PATCH/DELETE | `/api/universes`, `/api/universes/{id}` | CRUD universos (MB-4; auth + tu colección) |
| GET/POST, GET/PATCH/DELETE | `/api/factions`, `/api/factions/{id}` | CRUD facciones (MB-4; auth + tu colección) |
| GET | `/api/facets/universes`, `/api/facets/factions` | Facetas MB-4 con conteos (alias bajo `/api/minis/facets/…`) |
| GET | `/api/minis/{id}/dataset` | Multi-vista + phash + embedding (dataset CV/DM) |
| POST | `/api/minis/{id}/images/sign` | Firma Cloudinary (`public_id` esperado) |
| POST | `/api/imports/excel/direct` | Carga masiva directa (multipart + `mapping` JSON) |
| GET | `/api/agent/search?query=` | Búsqueda híbrida texto+vector (RRF), autenticada y por colección; ver sección «Búsqueda híbrida» |
| GET/PUT/PATCH/POST | `/api/table/state` | Estado de mesa persistido por colección (MB-3) |
| POST | `/api/table/reset` | Resetea la mesa a `story` sin tokens (MB-3) |
| POST/PATCH/DELETE | `/api/table/tokens`, `/api/table/tokens/{id}` | Tokens atómicos de la mesa (MB-3) |
| GET | `/api/openapi_mcp.json` | Manifiesto de tools para DM agéntico |
| GET | `/health` | `{"ok":true}` |

Swagger local: `http://127.0.0.1:8000/docs`.

### Búsqueda híbrida — `GET /api/agent/search`

Busca **solo en la colección del usuario del Bearer** (con Supabase configurado
sin token válido devuelve `401`; el `collection_id` del query string se ignora
como fuente de verdad). Sin Supabase configurado cae a `demo-local`
(`DEMO_STORE`/`SEEDS`) para desarrollo local.

Flujo: texto (ilike en `name`/`slug` + `lore.story`/`character_origin`, más
suplemento normalizado en Python para aliases y tildes — el ilike de Postgres
no quita tildes), vector (embedding de la query vía `services/embeddings.py` +
RPC `match_miniatures` de `011_search.sql`, similitud ≥ 0.25) y fusión
**Reciprocal Rank Fusion** (`score = Σ 1/(60+rank)`), deduplicando por mini y
recuperando las filas completas en una query (`sb_get_minis_by_ids`). Nunca se
devuelve el vector crudo. Query vacía: favoritas primero, luego recientes.

| Parámetro | Defecto | Nota |
|---|---|---|
| `query` | `""` | Vacía = destacadas/recientes de tu colección |
| `limit` / `offset` | `12` / `0` | `limit` acotado a 50 |
| `type`, `size_category`, `paint_status`, `grid_cells` | — | Filtros exactos sobre `miniatures` |
| `tags` (o `tag`) | — | Lista separada por comas (lógica O) |
| `universe_id`, `faction_id` | — | MB-4: ids/slugs de `universes`/`factions` si la fila trae enlaces; compat: strings viejos siguen mapeando a `rpg_profile.system`/`faction` |

Respuesta: `query`, `items[]`, `total`, `mode`, `degraded`, `took_ms`. Cada
item: `mini_id`, `name`, `type`, `tags`, `snippet`, `cover_url`, `score`,
`match` (`text`|`vector`|`hybrid`), `completeness_score`.

- `mode="hybrid"`, `degraded=false`: hay candidatos vectoriales.
- `mode="text"`, `degraded=true`: sin módulo/proveedor de embeddings, sin RPC
  (migración 011 no aplicada) o colección aún sin vectores → 200 solo texto.
- `mode="demo-local"`: Supabase no configurado en este entorno.

Tests (sin red ni credenciales, con fakes de Supabase):
`cd api && python -m pytest -q` (instala antes `pip install -r requirements-dev.txt`).
### Universos y facciones — MB-4 (migración `012_universes_factions.sql`)

Universo y facción son **entidades de primera clase**, no tags:

- **Tablas**: `universes` (por `collection_id`, `unique(collection_id, slug)`),
  `factions` (por `universe_id`, jerarquía con `parent_faction_id`, `color`),
  `miniature_universes` y `miniature_factions` (enlaces con `source`/
  `confidence`, y `role` en facciones). RLS análoga a `miniatures`: solo el
  dueño de la colección ve y edita. Trigger `updated_at` en ambas entidades.
- **Fuente de verdad**: `miniature_factions`. `rpg_profile.faction` se sigue
  escribiendo como string por compatibilidad con clientes viejos, pero la
  API y el dataset leen las entidades.
- **Excel/CSV**: columnas `Universo`/`Universe` y `Faccion`/`Faction` mapean
  a los grupos `mundo.universe` / `mundo.faction` (grupo nuevo en la
  clasificación de campos) y **ya no caen a tags**. Al importar se hace
  upsert por slug dentro de tu colección y se crean los enlaces; reimportar
  es idempotente. Ejemplo de hoja:

  | Nombre | Universo | Faction | Tags |
  |---|---|---|---|
  | Guerrero Uno | Reinos Olvidados | Elfos del Bosque | Fantasy, Heroe |

  En el ejemplo, `Fantasy`/`Heroe` son tags; `Reinos Olvidados` es un
  universo y `Elfos del Bosque` una facción suya. Si una fila trae solo
  `Faccion`, la facción cuelga del universo reserva **«Sin universo»**
  (`sin-universo`) creado por colección — decisión documentada en
  `api/services/world.py`: así el `unique(universe_id, slug)` funciona
  (los NULL nunca colisionan en Postgres) sin mezclar usuarios.
- **Minis**: `MiniIn` acepta `universe`/`faction` (strings, upsert por slug)
  y/o `universe_id`/`faction_id` (el id manda). Crear/editar/importar
  resuelve y enlaza; los filtros `GET /api/minis?universe_id=&faction_id=`
  (también aceptan slug) filtran por los enlaces. `GET /api/minis/{id}/dataset`
  incluye `universe` y `factions` como **objetos**.
- **Slug**: `slugify` estable en alta por API; en colisión, sufijo `-v2`,
  `-v3`… Renombrar conserva el slug salvo que se pida otro explícitamente.
  (Importar no usa sufijación: mismo nombre = misma fila.)
- **Backfill de tags viejos**: no se convierte nada automáticamente. El
  humano declara el mapping y corre
  `python api/scripts/backfill_universes_factions.py --mapping mapping.csv --dry-run`
  (informe sin escrituras) y sin `--dry-run` para aplicar. CSV con columnas
  `tag,kind,parent` (`kind` = `universe`|`faction`|`tag`; `parent` = universo
  de la facción). Los tags y `miniature_tags` **no se borran**: quitar el tag
  tras confirmar el enlace es un paso manual aparte.


### Estado de mesa — MB-3 (migración `013_table_state_v2.sql`)

El estado del tablero/proyector ya **no vive en un dict global en memoria**:
se persiste en `public.table_state` (1 fila por `collection_id`, RLS del
dueño activa desde `001`), con `version` (concurrencia optimista),
`updated_by`, `scene_id`, `lighting`, `audio` y `projector` (JSONB), check de
fase ampliado a `story|movement|combat|downtime|ended` (+`narrativa` legacy)
y trigger de `updated_at`. Dos colecciones nunca comparten estado y reiniciar
la API no pierde nada si Supabase está configurado (sin Supabase, fallback en
memoria **keyed por colección**, `api/routers/table.py`).

| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/table/state` | Estado de la colección del token (ver auth) |
| PUT | `/api/table/state` | Reemplazo completo. Con `version` que no coincide → `409` con `current_version`; sin `version`, última escritura gana e incrementa |
| PATCH | `/api/table/state` | Actualización parcial (mismo chequeo de `version` si viene) |
| POST | `/api/table/state` | Alias legacy (ver compatibilidad) |
| POST | `/api/table/reset` | Vuelve a `story`, sin tokens |
| POST/PATCH/DELETE | `/api/table/tokens[/{id}]` | Alta/edición/baja atómica de tokens (reintenta ante conflicto de versión) |

- **Modelo** (`TableStateIn`, `extra="forbid"`): `phase`, `grid_visible`,
  `tokens`, `scene_id`, `lighting`, `audio`, `projector`, `version?`.
  `TokenIn`: `id` (se genera si falta), `mini_id`, `actor_id`, `label`,
  `emoji`, `x`, `y`, `z`, `rot`, `size`, `color`, `visible`, `conditions`.
  Validación (`422` si falla): máx. 200 tokens, `x`/`y` en 0..200, `label`
  ≤ 80, color hex (`#RGB`/`#RRGGBB`/`#RRGGBBAA`), ids únicos y estado
  serializado ≤ 256 KB. `narrativa` se guarda en su forma canónica `story`.
  Si `grid_visible` no viene en un PUT, se deriva (`phase == "movement"`).
- **Auth**: con Supabase configurado, las **escrituras siempre exigen Bearer
  válido (401)** y las lecturas también por defecto. Si
  `TABLE_PUBLIC_READ=1`, la lectura sin token se permite **solo** con
  `collection_id` explícito (sin fallback a la primera colección). Si llega
  `collection_id` junto a un token, debe ser el del usuario (**403** si no).
  Nunca se usa `get_default_collection()`.
- **Proyector**: `web/app/proyector/page.tsx` hace polling de
  `GET /api/table/state` cada ~1,5 s con el token de `mb_session` y refleja
  `phase`/`grid_visible`/tokens desde la API (tecla G y botón hacen PATCH
  best-effort). `localStorage` queda solo para calibración de pantalla
  (`mb_screen_cm`) y la sincronización de la ventana pop (`mb_proj`).

> **Compatibilidad TTRPG-Assistant**: su `POST /api/table/state` con
> `{phase:"narrativa", grid_visible, tokens:[{nombre, emoji, x, y}], escena}`
> sigue funcionando: `narrativa`→`story`, `nombre`→`label` (con `id`
> generado si falta), `escena`→`scene_id` (si es objeto, también queda en
> `projector.scene`), y sin `grid_visible` se deriva de `phase` como antes.
> **Ojo**: `MINIBASE_TOKEN` debe ser un **JWT válido de Supabase Auth del
> dueño de la colección**; un token inventado devuelve `401`. Tests:
> `api/tests/test_table_state.py`.

### Búsqueda híbrida — `GET /api/agent/search`

Busca **solo en la colección del usuario del Bearer** (con Supabase configurado
sin token válido devuelve `401`; el `collection_id` del query string se ignora
como fuente de verdad). Sin Supabase configurado cae a `demo-local`
(`DEMO_STORE`/`SEEDS`) para desarrollo local.

Flujo: texto (ilike en `name`/`slug` + `lore.story`/`character_origin`, más
suplemento normalizado en Python para aliases y tildes — el ilike de Postgres
no quita tildes), vector (embedding de la query vía `services/embeddings.py` +
RPC `match_miniatures` de `011_search.sql`, similitud ≥ 0.25) y fusión
**Reciprocal Rank Fusion** (`score = Σ 1/(60+rank)`), deduplicando por mini y
recuperando las filas completas en una query (`sb_get_minis_by_ids`). Nunca se
devuelve el vector crudo. Query vacía: favoritas primero, luego recientes.

| Parámetro | Defecto | Nota |
|---|---|---|
| `query` | `""` | Vacía = destacadas/recientes de tu colección |
| `limit` / `offset` | `12` / `0` | `limit` acotado a 50 |
| `type`, `size_category`, `paint_status`, `grid_cells` | — | Filtros exactos sobre `miniatures` |
| `tags` (o `tag`) | — | Lista separada por comas (lógica O) |
| `universe_id`, `faction_id` | — | MB-4: ids/slugs de `universes`/`factions` si la fila trae enlaces; compat: strings viejos siguen mapeando a `rpg_profile.system`/`faction` |

Respuesta: `query`, `items[]`, `total`, `mode`, `degraded`, `took_ms`. Cada
item: `mini_id`, `name`, `type`, `tags`, `snippet`, `cover_url`, `score`,
`match` (`text`|`vector`|`hybrid`), `completeness_score`.

- `mode="hybrid"`, `degraded=false`: hay candidatos vectoriales.
- `mode="text"`, `degraded=true`: sin módulo/proveedor de embeddings, sin RPC
  (migración 011 no aplicada) o colección aún sin vectores → 200 solo texto.
- `mode="demo-local"`: Supabase no configurado en este entorno.

Tests (sin red ni credenciales, con fakes de Supabase):
`cd api && python -m pytest -q` (instala antes `pip install -r requirements-dev.txt`).

## Despliegue

- **Web → Vercel**: importa `web/`, envs `NEXT_PUBLIC_*`.
- **API → Render/Fly**: comando `uvicorn main:app`, envs de `api/.env`
  (incluye `SUPABASE_SECRET_KEY`, jamás al frontend).
- **Supabase**: Auth → Providers → Email → desactiva registros públicos si la
  colección es solo tuya; cambia la password temporal tras el primer login.

## Roadmap

- [ ] `002_vector.sql` + `POST /vision/match` (foto webcam → top-5, umbral 0.85)
- [ ] Embeddings CLIP + `phash` al subir imagen (`vision.py`)
- [ ] Backup frío Drive/R2 automático (`backup_url` + `pg_dump` semanal)
- [ ] `spawn_scenario` correlador minis ↔ escenarios para el DM
- [ ] Deploy productivo Vercel + Render

## Licencia

MIT — ver `LICENSE`.
