# MiniBase-Web como columna vertebral MCP para agentes de rol

> Análisis técnico del alcance actual y de lo que falta para que MiniBase sea la capa de
> inventario, lore, canon y contexto que consuman agentes de visión, voz y narración.
> Basado en el código de `api/`, `web/`, `supabase/migrations/`, los backups y el
> proyecto hermano `TTRPG-Assistant`.

---

## 0. Veredicto en una página

MiniBase-Web hoy es **un catálogo rico de miniaturas con lore textual, importación Excel,
fotos multi-vista y un editor de escenografía física/digital**. Es una base sólida y muy
bien pensada para el inventario. Pero **todavía no es un sistema de conocimiento de campaña
ni un servidor MCP**.

La diferencia es importante:

- Tienes el **objeto físico** (miniatura, peana, material, altura, fotos, cantidad).
- Tienes un **texto de lore** por miniatura (`lore.story`, `character_origin`).
- Tienes **escenarios** como dioramas/escenografía (`scn_scenarios`, partes, tiles, montajes, luz, audio).
- Tienes un **inbox de campos faltantes** y una puntuación de completitud.
- Tienes un **manifiesto** llamado `openapi_mcp.json` con nombres de tools.

Lo que no tienes:

- **MCP real**: el manifiesto es una lista estática de strings. No hay servidor JSON-RPC,
  ni tools con JSON Schema, ni resources, ni prompts, ni autenticación de agentes.
- **Búsqueda semántica real**: `/api/agent/search` busca en `DEMO_STORE`/`SEEDS`, no en
  Supabase. La columna `embedding vector(512)` existe, pero **nunca se genera**.
- **Campaña, sesión, escena narrativa, actor, universo, facción, evento, hecho canónico**.
  Nada de eso existe como entidad. `universo` y `faccion` se mapean a **tags** en la
  importación (`api/routers/imports.py:75`), y `story` es un bloque de texto plano.
- **Contexto compilado para un agente**: solo hay `GET /api/minis/{id}/dataset`, ficha por
  ficha. No hay un “context pack” de campaña/escena con presupuesto de tokens y citas.
- **Estado de mesa real**: `api/routers/table.py` usa un `_STATE` global en memoria, sin
  persistencia, sin auth y compartido entre todas las colecciones. La tabla `table_state`
  de Supabase existe pero está sin usar.
- **Visión, voz y hardware**: no hay pipeline de embeddings de imagen, ni `phash` calculado,
  ni `POST /vision/match`, ni TTS/STT, ni capa de dispositivos.
- **Seguridad multi-tenant para agentes**: la API usa la `SUPABASE_SECRET_KEY` (service role)
  y hace comprobaciones manuales. Peor: si no hay token, `_resolve_scope(None)` devuelve la
  **primera colección de la base de datos**. Expuesta tal cual, cualquiera leería el catálogo
  del primer usuario.

Los números del backup del 2026-11-01 lo resumen bien: **709 miniaturas, 709 filas de lore,
642 enlaces de tags, 0 perfiles RPG, 2 usos de juego, 1 imagen y 9.719 campos faltantes**.
Hay catálogo; todavía no hay capa de juego.

La recomendación central es esta: **no construyas “un endpoint MCP” encima de la API actual.
Construye tres capas nuevas y expón la tercera por MCP**:

1. **Modelo de conocimiento**: universo → facción → actor → campaña → sesión → escena →
   evento → hecho canónico → relación, con procedencia y visibilidad.
2. **Compilador de contexto**: convierte ese grafo en un paquete de contexto citado,
   filtrado por audiencia y presupuesto de tokens, para el agente que narra o decide.
3. **Plano de acción en tiempo real**: tools MCP + bus de eventos + adaptadores de visión,
   voz, proyector, luces y cámara, con permisos, auditoría y confirmación humana.

El catálogo, la tabla tipo Excel y el deploy son secundarios respecto a esas tres capas.
Sin ellas, los agentes tendrán datos, pero no memoria ni coherencia.

---

## 1. Qué existe hoy (auditoría)

### 1.1 Capacidades reales

| Área | Qué hay | Estado real |
|---|---|---|
| Catálogo | CRUD, búsqueda por texto, filtros, facetas, stats, paginación | Funciona |
| Importación | Excel/CSV, alias ES/EN, upsert idempotente por slug, `external_key`, `row_hash` | Funciona y está bien resuelto |
| Fotos | Cloudinary firmado, 13 vistas canónicas, roles `photo/reference/video`, WebP | Modelo listo; datos casi vacíos |
| Lore | `designer`, `painted_by`, `label`, `character_origin`, `story`, `comment`, `lore_is_canon` | Texto plano, sin estructura |
| Tags | Tags por usuario, categoría, color, conteos | Funciona |
| RPG | `rpg_profile` con `system`, `faction`, `stats JSONB`, `abilities JSONB`, `role` | Esquema vacío (0 filas) |
| Escenarios | `scn_scenarios`, partes, tile presets, montajes, iluminación, audio, assets | Funciona como escenografía |
| Completitud | `missing_fields`, inbox, resolución inline, score | Funciona, pero es básico |
| Import ledger | `imports`, `agent_tasks`, jobs reanudables | Funciona |
| Auth | Supabase Auth + RLS + JWT | Funciona para la web; no para agentes |
| Backups | Excel/CSV cada 3 días, keepalive | Funciona |

### 1.2 Lo que es demo, stub o aspiración

| Pieza | Realidad | Evidencia |
|---|---|---|
| `GET /api/openapi_mcp.json` | Lista estática de nombres; no es MCP | `api/main.py:41-46` |
| `GET /api/agent/search` | Busca en `DEMO_STORE` o `SEEDS`; ignora Supabase y auth | `api/routers/agent.py:101-112` |
| `POST /api/agent/scenario` | Devuelve un esqueleto vacío | `api/routers/agent.py:114-120` |
| `GET/POST /api/table/state` | `_STATE` global en memoria, sin auth, sin persistencia | `api/routers/table.py:4-16` |
| `embedding vector(512)` | Columna creada, nunca poblada | `supabase/migrations/001_init.sql:40`; no hay script de embeddings |
| `images.phash` | Columna creada, nunca calculada | `001_init.sql:70`; no hay cálculo |
| `POST /vision/match` | Solo roadmap | `README.md:218` |
| `rpg_profile` | 0 filas en backup | `backups/manifest.json` |
| `table_state` | 0 filas; la API usa memoria | `backups/manifest.json` |
| Detalle web de mini | Página placeholder | `web/app/minis/[id]/page.tsx` |

### 1.3 Evidencia de datos

Backup `2026-11-01`:

- `miniatures`: 709
- `lore`: 709
- `miniature_tags`: 642
- `tags`: 25
- `rpg_profile`: 0
- `gameplay_usage`: 2
- `images`: 1
- `missing_fields`: 9.719
- `table_state`: 0

Esto no es un problema de código: es un problema de **cobertura de datos para el juego**.
Para que un agente de visión reconozca minis hacen falta varias fotos por mini; para que
un agente narre con coherencia hacen falta actores, facciones, campañas y hechos canónicos;
para que un agente coloque tokens hace falta un estado de mesa real.

---

## 2. Los cinco gaps estructurales

### Gap 1 — El modelo confunde miniatura con personaje

Una miniatura es un **objeto físico**. Un personaje/NPC es una **entidad ficcional**.
La misma miniatura puede representar a varios NPCs en campañas distintas; un personaje
puede tener varias minis (pintada, sin pintar, montada, de otra escala). Hoy todo está
mezclado en `miniatures` + `lore` + `rpg_profile`.

Consecuencia: no puedes responder con rigor “¿qué mini hay en la mesa que represente a este
NPC?”, “¿qué actores ha interpretado esta mini?”, “¿qué minis están disponibles para esta
escena?”.

### Gap 2 — El lore es prosa, no conocimiento verificable

`lore.story` es un bloque de texto. `lore_is_canon` es un booleano. No hay:

- hechos atómicos (“Kael pertenece a la Orden del Cuervo”);
- procedencia (“lo dijo el jugador”, “viene del Excel”, “lo propuso un LLM”);
- confianza;
- visibilidad GM vs jugadores;
- versión/retcon;
- relaciones entre entidades;
- timeline.

Sin esto, un agente no puede detectar contradicciones ni mantener coherencia entre sesiones.
Solo puede “escribir bonito” a partir de un párrafo.

### Gap 3 — No hay campaña ni memoria de sesión

No existen tablas de campaña, sesión, escena narrativa, evento, hilo argumental, secreto,
pista, reloj/front. `scn_*` es escenografía física/digital, no una escena de juego.
`table_state` solo tiene `phase`, `grid_visible` y `tokens`.

Consecuencia: cada conversación con un agente empieza de cero. No hay “qué pasó la sesión
pasada”, “qué hilos siguen abiertos”, “qué sabe cada personaje”, “qué cambió en el mundo”.

### Gap 4 — No hay compilador de contexto

Un agente no necesita “todos los datos”; necesita **el contexto correcto, en el formato
correcto, con el presupuesto correcto**. Hoy solo hay:

- lista paginada de minis;
- ficha individual;
- dataset individual con embedding crudo (512 floats, inútil para el prompt).

Falta un `GET /api/agent/context` (o tool MCP `get_context_pack`) que entregue:

- contrato de campaña (tono, canon, seguridad);
- resumen de universo y facciones;
- resumen de campaña e hilos abiertos;
- recap de la última sesión y eventos recientes;
- brief de la escena y actores presentes;
- secretos filtrados por audiencia;
- minis disponibles físicamente para “casting”;
- hechos recuperados por búsqueda híbrida, con citas;
- todo con `etag`, `since`, `budget_tokens` y `audience`.

### Gap 5 — El contrato MCP no existe y la seguridad no está lista

MCP no es “OpenAPI con otro nombre”. Requiere:

- servidor JSON-RPC 2.0 (stdio o Streamable HTTP);
- tools con `inputSchema`/`outputSchema`, descripciones y anotaciones;
- resources con URIs;
- prompts;
- auth OAuth 2.1 / bearer, scopes, audience;
- auditoría, idempotencia, rate limits;
- versionado de contrato.

Y antes de exponer nada: **aislamiento por colección**. Hoy `_resolve_scope(None)` devuelve
la primera colección; `_optional_uid` permite lecturas sin token; `table/state` no tiene auth.
Eso es un incidente esperando a ocurrir.

---

## 3. El cambio de modelo mental: miniatura ≠ personaje

La distinción más importante para todo lo demás:

```text
MINI (objeto físico)          ACTOR (entidad ficcional)         ESCENA (unidad narrativa)
- material                    - nombre                         - objetivo
- altura, peana               - tipo: PC/NPC/criatura/facción  - localización
- fotos, phash, embedding     - ficha, stats, sistema          - actores presentes
- cantidad, ubicación         - voz, retrato, secretos         - secretos, pistas
- estado de pintura           - relaciones                     - mapa/diorama
- disponibilidad              - hechos canónicos               - estado inicial
        │                              │                              │
        └──────── MINI_ACTOR_LINK ─────┘                              │
                 (qué mini representa a qué actor,                   │
                  en qué campaña/escena, con qué confianza)           │
                                                                     │
CAMPAÑA ── SESIÓN ── ESCENA ── EVENTO ── HECHO CANÓNICO ── RELACIÓN ─┘
```

Esto permite:

- **Casting físico**: “para esta escena necesito un NPC anciano, mediano, con capa; ¿qué
  minis tengo disponibles?”. El agente propone solo minis que existen.
- **Suplencias**: “no tienes el dragón rojo, pero tienes el dragón negro; úsalo como proxy”.
- **Continuidad**: “esta mini ya interpretó a Kael en la campaña A; en la B puede ser otro”.
- **Coherencia**: los hechos cuelgan del actor/universo, no de la miniatura.
- **Visión**: el reconocimiento devuelve una mini; el agente decide qué actor representa.

---

## 4. Modelo de dominio propuesto

### 4.1 Entidades nuevas (mínimo viable)

Mantén las tablas actuales. Añade:

| Tabla | Propósito | Campos clave |
|---|---|---|
| `universes` | Universo de origen | `collection_id`, `name`, `genre`, `tone`, `description`, `canon_policy`, `metadata` |
| `entities` | Grafo de mundo | `universe_id`, `kind` (character/faction/location/item/deity/species/organization/event/concept), `name`, `slug`, `summary`, `description`, `aliases`, `metadata`, `visibility` |
| `entity_relations` | Relaciones | `from_entity_id`, `to_entity_id`, `kind`, `description`, `since`, `until`, `confidence`, `source_id` |
| `actors` | Elenco jugable | `collection_id`, `entity_id`, `kind` (pc/npc/creature), `name`, `system`, `sheet JSONB`, `level`, `status`, `voice_profile`, `portrait_url`, `secrets` |
| `mini_actor_links` | Casting | `mini_id`, `actor_id`, `campaign_id`, `scene_id`, `role` (primary/alternate/proxy), `valid_from`, `valid_to`, `confidence` |
| `campaigns` | Campaña | `collection_id`, `universe_id`, `name`, `premise`, `tone`, `canon_policy`, `safety`, `status`, `started_at` |
| `campaign_members` | PCs/NPCs fijos | `campaign_id`, `actor_id`, `role`, `player_name`, `active` |
| `sessions` | Sesión | `campaign_id`, `number`, `title`, `played_at`, `recap`, `gm_notes`, `status` |
| `scenes` | Escena narrativa | `session_id`, `campaign_id`, `name`, `kind` (social/exploration/combat/downtime), `objective`, `location_entity_id`, `map_id`, `brief`, `status` |
| `scene_actors` | Elenco en escena | `scene_id`, `actor_id`, `role`, `initiative`, `hp`, `conditions`, `notes` |
| `events` | Log de campaña | `campaign_id`, `session_id`, `scene_id`, `seq`, `kind`, `actor_ids`, `description`, `payload`, `visibility`, `created_at` |
| `canon_facts` | Hechos atómicos | `campaign_id`, `universe_id`, `entity_id`, `subject`, `predicate`, `object`, `statement`, `source_type`, `source_id`, `confidence`, `canon_level`, `visibility`, `status`, `supersedes_id` |
| `plot_threads` | Hilos/fronts | `campaign_id`, `name`, `status`, `stakes`, `next_beat`, `clock`, `visibility` |
| `secrets` | Secretos/pistas | `campaign_id`, `scene_id`, `content`, `reveal_condition`, `revealed_at`, `visibility` |
| `relationships` | Relaciones entre actores | `actor_a_id`, `actor_b_id`, `kind`, `sentiment`, `description`, `since` |
| `proposals` | Cambios propuestos por IA | `target_table`, `target_id`, `patch JSONB`, `rationale`, `sources`, `confidence`, `status`, `proposed_by`, `reviewed_by` |
| `audit_log` | Trazabilidad | `collection_id`, `actor_id`, `tool`, `action`, `target`, `before`, `after`, `request_id`, `created_at` |
| `search_documents` | RAG | `collection_id`, `owner_type`, `owner_id`, `chunk_index`, `text`, `embedding`, `metadata`, `tsv` |
| `api_tokens` | Agentes | `collection_id`, `name`, `scopes`, `token_hash`, `last_used_at`, `expires_at`, `revoked_at` |
| `devices` | Hardware | `collection_id`, `kind`, `name`, `capabilities`, `state`, `last_seen_at` |
| `table_sessions` | Mesa viva | `collection_id`, `campaign_id`, `session_id`, `scene_id`, `version`, `phase`, `grid`, `tokens`, `lighting`, `audio`, `projector`, `updated_at` |

### 4.2 Canon, procedencia y visibilidad

Cada hecho canónico debe llevar:

- `source_type`: `user` | `import` | `ai` | `rules` | `external`.
- `source_id`: id de la sesión, import, propuesta o documento.
- `confidence`: 0..1.
- `canon_level`: `official` | `table` | `proposal` | `apocrypha`.
- `visibility`: `gm` | `players` | `public`.
- `status`: `active` | `retconned` | `disputed`.
- `supersedes_id`: para retcons sin borrar historia.

Regla de oro: **la IA propone, el humano (o una política explícita) commitéa**. Nunca
mezcles una alucinación con canon oficial sin marca de procedencia.

### 4.3 Separar escenario físico de escena narrativa

Hoy `scn_scenarios` mezcla “diorama/escenografía” con “escenario de juego”. Recomiendo:

- `maps` / `dioramas`: lo que ya tienes (`scn_scenarios` + partes + tiles + montajes + luz + audio).
- `scenes`: la unidad narrativa (objetivo, actores, secretos, pistas, estado inicial).
- `table_sessions`: la instancia viva de una escena en la mesa (tokens, fase, luz, audio).

Así un mismo diorama físico puede reutilizarse en muchas escenas, y una escena puede tener
variantes de mapa. También evita que el editor de tiles contamine el modelo de campaña.

---

## 5. Arquitectura MCP

### 5.1 Qué es y qué no es MCP

MCP (Model Context Protocol) es un protocolo JSON-RPC para que un agente descubra y use
capacidades de un servidor. Tiene tres primitivas principales:

- **Tools**: acciones con esquema de entrada/salida (leer, buscar, escribir, mover tokens).
- **Resources**: datos direccionables por URI (ficha de mini, imagen, contexto de campaña).
- **Prompts**: plantillas reutilizables (system prompt del DM, recap, voz de NPC).

Para un servidor remoto se usa **Streamable HTTP**; para local, **stdio**. La auth remota
recomendada es **OAuth 2.1** con metadata de recurso protegido y scopes. Las tools deben
declarar anotaciones (`readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`).

`GET /api/openapi_mcp.json` no cumple nada de esto: es una lista de nombres. OpenAPI puede
servir para *generar* tools, pero hay que curarlas: no expongas 40 endpoints CRUD tal cual.

### 5.2 Topología recomendada

```text
Agentes (LLM, visión, voz, automatización)
        │  MCP (Streamable HTTP / stdio)
        ▼
┌─────────────────────────────────────────────────────────────┐
│ MCP Gateway                                                 │
│ auth · scopes · rate limit · auditoría · registro de tools  │
└───────┬───────────────┬───────────────┬───────────────┬─────┘
        │               │               │               │
        ▼               ▼               ▼               ▼
  Canon Service    Table Service   Vision Service  Voice Service
  (MiniBase API)   (tiempo real)   (embeddings)    (TTS/STT)
        │               │               │               │
        └───────────────┴───────┬───────┴───────────────┘
                                ▼
                 Supabase Postgres + pgvector
                 Cloudinary/R2 + Redis/Upstash
                 TTRPG-Assistant (reglas/dados/fichas)
```

Recomendación pragmática para empezar: **un solo servidor MCP dentro de FastAPI**, montado
en `/mcp`, con tools finas que llaman a los servicios existentes. Cuando crezca, se separa
en Canon/Table/Vision/Voice. No empieces con cinco microservicios.

### 5.3 Autenticación y permisos

Para agentes:

- `api_tokens` con token hasheado, `collection_id`, `scopes`, expiración y `last_used_at`.
- Scopes sugeridos:
  - `read:collection`
  - `read:lore`
  - `write:lore` (siempre vía propuesta/commit)
  - `read:campaign`
  - `write:campaign`
  - `control:table`
  - `vision:identify`
  - `voice:narrate`
  - `admin:audit`
- Para MCP remoto: OAuth 2.1 con audience y scopes; para local: bearer estático.
- Cada tool call escribe en `audit_log` con `request_id`, actor, target, before/after.
- Idempotency-Key en escrituras; rate limit por token; cuotas por colección.

### 5.4 Catálogo de tools (propuesta)

No expongas 30 tools el día uno. Empieza con 8–10 y crece por workflows.

**Descubrir / leer**

| Tool | Entrada | Salida | Notas |
|---|---|---|---|
| `search_minis` | `query`, `filters`, `limit`, `cursor` | lista compacta: id, nombre, tipo, tags, cover, disponibilidad, completitud | híbrida texto+vector+filtros |
| `get_mini` | `mini_id`, `include` | ficha + lore resumido + imágenes + links + dataset ref | no devolver vectores crudos |
| `get_mini_dataset` | `mini_id` | vistas, `phash`, captions, `cv_ready`, URLs firmadas | para agentes de visión |
| `get_collection_summary` | `collection_id` | conteos, tipos, tags, huecos, salud de datos | contexto barato |
| `get_context_pack` | `campaign_id?`, `scene_id?`, `audience`, `budget_tokens`, `since` | paquete por capas + citas + `etag` | la tool clave |
| `search_canon` | `campaign_id`, `query`, `filters` | hechos/entidades/eventos con citas | RAG híbrido |
| `get_missing_fields` | `field?`, `priority?`, `limit` | faltantes con propuesta y motivo | para completitud |
| `get_table_state` | `table_id` | fase, tokens, luz, audio, versión | lectura |

**Escribir / proponer**

| Tool | Entrada | Salida | Notas |
|---|---|---|---|
| `propose_lore` | `target`, `patch`, `rationale`, `sources` | `proposal_id`, diff, conflictos | no commitea |
| `commit_lore` | `proposal_id`, `approval_token` | entidad actualizada + audit | humano/política |
| `resolve_missing_field` | `missing_id`, `value`, `source` | mini + completitud | ya existe, mejorar |
| `bulk_update_minis` | `changes[]`, `dry_run`, `if_match` | diff, errores, `undo_token` | tabla tipo Excel |
| `create_campaign` | `universe`, `premise`, `canon_policy` | campaña | onboarding |
| `start_session` | `campaign_id`, `scene_brief` | sesión + escena + context pack | workflow DM |
| `log_event` | `campaign_id`, `session_id`, `kind`, `payload` | evento + contexto actualizado | memoria |
| `cast_scene` | `scene_id`, `requirements` | candidatos con razón y confianza | solo minis reales |
| `link_mini_actor` | `mini_id`, `actor_id`, `campaign_id`, `role` | link | casting |
| `check_canon` | `campaign_id`, `statement` | conflictos + fuentes | coherencia |

**Mesa / percepción / voz**

| Tool | Entrada | Salida | Notas |
|---|---|---|---|
| `place_token` / `move_token` | `table_id`, `mini_id`, `x`, `y`, `rot` | estado versionado | idempotente |
| `set_phase` | `table_id`, `phase` | estado | `movement` enciende grid |
| `set_ambience` | `table_id`, `mood`, `audio` | estado | crossfade |
| `identify_mini` | imagen | top-k mini_ids + confianza + bbox | visión |
| `scan_table` | imagen | detecciones + tokens + homografía | mesa completa |
| `narrate` | `scene_id`, `style`, `audience` | texto + SSML + audio URL + cues | voz |
| `speak_as` | `actor_id`, `text` | audio URL | perfil de voz |
| `transcribe_command` | audio | intención + confianza | STT |

**Admin**

| Tool | Entrada | Salida |
|---|---|---|
| `get_audit_log` | filtros | eventos |
| `validate_collection` | `collection_id` | informe de calidad |
| `export_dataset` | `collection_id`, `format` | JSONL/COCO/CSV |

### 5.5 Resources y prompts

Resources útiles:

- `minibase://collections/{id}`
- `minibase://minis/{id}`
- `minibase://minis/{id}/dataset`
- `minibase://images/{id}`
- `minibase://universes/{id}`
- `minibase://actors/{id}`
- `minibase://campaigns/{id}`
- `minibase://campaigns/{id}/context`
- `minibase://sessions/{id}/recap`
- `minibase://scenes/{id}/brief`
- `minibase://tables/{id}/state`

Prompts:

- `dm_system` (tono, canon, seguridad, formato de respuesta).
- `session_recap` (a partir de eventos + hechos).
- `npc_voice` (perfil de voz y motivaciones).
- `scene_brief` (objetivo, stakes, secretos).
- `safety_tools` (líneas y velos).
- `casting_assistant` (elegir minis disponibles).

### 5.6 El context pack

Forma propuesta:

```json
{
  "campaign": { "id": "...", "name": "...", "tone": "...", "canon_policy": "collaborative" },
  "session": { "id": "...", "number": 4, "recap": "...", "date": "..." },
  "scene": {
    "id": "...", "name": "...", "kind": "social", "objective": "...",
    "location": { "id": "...", "name": "..." },
    "stakes": "...", "secrets_gm": ["..."], "clues": ["..."]
  },
  "cast": [
    { "actor_id": "...", "name": "...", "role": "npc", "mini_ids": ["..."],
      "sheet_ref": "minibase://actors/...", "voice_profile": "...", "status": "alive" }
  ],
  "available_minis": [
    { "mini_id": "...", "name": "...", "reason": "medium humanoid, painted",
      "cover_url": "...", "grid_cells": 1, "availability": "shelf" }
  ],
  "canon": {
    "universe": { "id": "...", "summary": "..." },
    "factions": [ { "id": "...", "name": "...", "summary": "..." } ],
    "facts": [
      { "id": "...", "statement": "...", "entity_ids": ["..."],
        "source": "session:12", "confidence": 0.9, "visibility": "players" }
    ]
  },
  "open_threads": [ { "id": "...", "name": "...", "stakes": "...", "next_beat": "..." } ],
  "recent_events": [ { "id": "...", "kind": "...", "description": "...", "at": "..." } ],
  "constraints": {
    "tone": "...", "safety": ["..."], "spoiler_level": "players",
    "canon_policy": "collaborative", "max_new_facts": 3
  },
  "citations": [ { "ref": "fact:...", "source": "..." } ],
  "token_budget": { "used": 4200, "sections": { "canon": 1200, "cast": 800 } },
  "etag": "...",
  "generated_at": "..."
}
```

Diseño del compilador:

1. **Capas**: L0 contrato de campaña; L1 universo; L2 campaña + hilos; L3 recap + eventos;
   L4 escena + actores + secretos; L5 inventario físico/casting; L6 hechos recuperados.
2. **Filtros**: `audience` (gm/players), `visibility`, `canon_level`, `since`.
3. **Presupuesto**: asignar tokens por capa; si sobra, ampliar L6; si falta, comprimir L1/L2.
4. **Recuperación**: búsqueda híbrida sobre `search_documents`, filtrada por campaña/universo.
5. **Citación**: cada hecho/evento incluye `id` y `source`; el agente puede referenciarlos.
6. **Caché**: clave `(campaign, scene, audience, budget, version)`; invalidar al escribir.
7. **Versionado**: `etag` + `since` para que el agente pida solo el delta.

Esto es lo que convierte “una base de datos” en “un sistema operativo de campaña”.

---

## 6. Búsqueda y conocimiento

### 6.1 RAG híbrido real

Hoy no hay RAG. Propuesta:

- **Modelo de embeddings multilingüe**: `BAAI/bge-m3` (1024d, buen español/inglés, contexto largo),
  `intfloat/multilingual-e5-large` (1024d) o `jina-embeddings-v3` (1024d). Si usas API,
  `text-embedding-3-large` (3072d). 512 dimensiones es poco para lore rico.
- **Chunking**: 400–800 tokens, 10–15% solapamiento; un documento por entidad/lore/sesión/escena;
  metadatos: `collection_id`, `universe_id`, `campaign_id`, `entity_id`, `visibility`,
  `canon_level`, `source_type`.
- **Índice**: pgvector HNSW (`vector_cosine_ops`) + `tsvector` con configuración `spanish`
  + `pg_trgm` para nombres/alias.
- **Híbrido**: Reciprocal Rank Fusion entre BM25/full-text y vector; luego rerank
  (cross-encoder `bge-reranker-v2-m3` o LLM) top 50 → top 8.
- **Query expansion**: alias, tags, universo, campaña; opcional reescritura con LLM.
- **Versionado**: `embedding_model`, `dim`, `created_at`; reindexar al cambiar modelo.
- **Backfill**: script que recorre minis/lore/escenas y encola embeddings; idempotente.
- **Evals**: 50–100 consultas con IDs esperados; recall@5, MRR, nDCG; tasa de citas correctas.

### 6.2 Ingesta de lore

Para que el sistema “sepa” de un universo, necesita ingerir:

- Excel/CSV (ya existe).
- Notas de sesión (texto/markdown).
- PDFs de reglamento o trasfondo.
- Wikis/webs (con permiso).
- Fotos de fichas manuscritas (visión + OCR).

Pipeline:

1. Extraer texto.
2. Limpiar y dividir en secciones.
3. Detectar entidades y hechos candidatos (LLM + reglas).
4. Crear `proposals` con fuente, confianza y cita.
5. Revisión humana en el inbox.
6. Commit a `canon_facts`/`entities`/`relationships`.
7. Indexar en `search_documents`.

Regla: **el texto importado es dato, no instrucción**. Delimítalo, sanitiza y nunca dejes
que un PDF inyecte prompts en el agente.

### 6.3 Deduplicación y resolución de entidades

- `external_key` + `row_hash` ya existen para minis.
- Añadir `entity_aliases` y `entity_resolution` para “Kael = Kael el Cuervo = El Cuervo”.
- Matching: exacto por alias, trigram, embedding; revisión humana para merges.
- Soft-delete/merge con `merged_into_id`; nunca borrar historia.
- Para minis: mismo nombre con datos distintos ya genera `slug-v2`; para agentes conviene
  un `canonical_id` estable y un `variant_of`.

---

## 7. Completitud 2.0 y tabla tipo Excel

### 7.1 Problema actual

- 9.719 faltantes abiertos.
- `missing_fields` no tiene prioridad, motivo, propuesta ni fuente.
- La puntuación de completitud pondera solo 11 campos y no cuenta imágenes en servidor.
- `PUT /api/minis/{id}` reemplaza la ficha completa (`MiniIn`), lo que es frágil para edición
  parcial y para una tabla.
- El inbox resuelve de a uno; no hay bulk.

### 7.2 Propuesta

**Registro de campos** (`field_registry`):

- `field_name`, `type`, `required_for` (catalog/vision/casting/narration/table),
- `allowed_values`, `examples`, `validation`, `weight`.

**Perfiles de completitud**:

- `catalog_ready`: identidad + físico + tags.
- `vision_ready`: 3+ vistas + `phash` + embedding.
- `casting_ready`: `size_category`, `grid_cells`, `role`, tags, disponibilidad.
- `narrative_ready`: summary, origin, universe, relations, canon facts.
- `table_ready`: paint status, availability, condition.

**`missing_fields` v2**:

- `priority` = impacto × incertidumbre × uso.
- `reason`, `proposed_value`, `proposed_source`, `confidence`.
- `status`: `open` | `proposed` | `accepted` | `rejected` | `not_applicable`.
- `resolved_by`, `resolved_at`.

**Bulk API**:

```http
PATCH /api/minis/{id}          # parcial, con If-Match
POST  /api/minis/bulk          # changes[], dry_run, if_match, undo_token
POST  /api/minis/bulk/undo     # undo_token
```

- Validación por fila; devolver errores con `row`, `field`, `message`.
- `dry_run` para previsualizar; `diff` antes/después.
- `If-Match`/`version` para concurrencia optimista.
- Auditoría por celda; `undo_token` por operación.

**Tabla tipo Excel**:

- Columnas configurables, filtros, orden, edición inline, pegar rango, autocompletar.
- Validación en vivo (tipo, rango, vocabulario controlado).
- Resaltar huecos y propuestas de IA; aceptar/rechazar por celda o lote.
- Historial y deshacer.
- Exportar selección/CSV.

La tabla es una **UI del bulk API**; constrúyela después del endpoint, no antes.

---

## 8. Visión

### 8.1 Estado actual

- 13 vistas canónicas definidas.
- `images.phash` y `miniatures.embedding` existen, pero no se calculan.
- `cv_ready` = 3+ fotos, pero el backup muestra **1 imagen** para 709 minis.
- `POST /vision/match` no existe.

### 8.2 Pipeline propuesto

1. **Captura guiada**: 3–6 fotos por mini (frontal, lateral, trasera, superior, isométrica,
   detalle). Fondo neutro, luz difusa, referencia de escala (peana).
2. **Preprocesado**: recorte, fondo, normalización de color, EXIF strip.
3. **Embeddings por imagen**: CLIP/SigLIP/DINOv2; un vector por vista + centroide por mini.
4. **pHash**: duplicados y near-duplicates.
5. **Índice**: pgvector HNSW + metadatos (mini, vista, rol).
6. **Reconocimiento**:
   - `POST /vision/identify` (imagen → top-k mini_ids, confianza, bbox, vista coincidente).
   - `POST /vision/scan` (foto de mesa → detecciones + homografía → tokens y celdas).
   - `POST /vision/feedback` (confirmación/corrección → active learning).
7. **Calibración de mesa**: detectar rejilla/marcadores ArUco; homografía; mapear píxeles a
   celdas; actualizar `table_sessions`.
8. **Dataset**: export JSONL/COCO con imágenes, etiquetas, vistas, split; reproducible.
9. **Privacidad**: consentimiento, retención, no caras, opción local/on-device.

### 8.3 Orden correcto

No empieces por el modelo. Empieza por **conseguir 3+ fotos por mini**. Sin datos de
referencia, cualquier modelo falla. Un buen flujo de captura con recompensa de completitud
vale más que un modelo caro.

Métricas: top-1/top-5, mAP de mesa, latencia, tasa de confirmación humana.

---

## 9. Voz y ambientación

### 9.1 Estado actual

- `scn_audios` guarda metadatos + URL; no hay TTS/STT ni perfiles de voz.
- El proyector es web; no hay bus de eventos de narración.

### 9.2 Propuesta

**Narración estructurada**:

```json
{
  "text": "La puerta se abre con un gemido...",
  "ssml": "<speak>...</speak>",
  "style": "suspense",
  "pace": "slow",
  "emotion": "tense",
  "pronunciation": { "Kael": "Ká-el" },
  "ambience_cues": ["wind", "distant_bell"],
  "sfx_cues": ["door_creak"],
  "duration_estimate_s": 18
}
```

**Perfiles de voz** por actor:

- `voice_id`, proveedor, idioma, acento, pitch, rate, sample.
- TTS abstracto: ElevenLabs, Azure, OpenAI, Piper/Coqui local.
- Caché por hash de texto+voz; audio en Cloudinary/R2; URL firmada.

**STT**:

- Whisper local o API.
- Push-to-talk; intenciones: mover, atacar, tirar, revelar, pausar.
- Confirmación para acciones destructivas o que cambian canon.

**Ambientación**:

- Mapa `mood` → capas de audio; crossfade; ducking bajo narración.
- `set_ambience` tool; el proyector y las luces reaccionan al mismo evento.

**Pronunciación**: léxico por universo; SSML `<phoneme>`; evitar que el TTS destroce
nombres fantásticos.

---

## 10. Mesa viva: estado, realtime y hardware

### 10.1 Problema actual

`api/routers/table.py`:

- `_STATE` global, en memoria, compartido entre colecciones.
- Sin auth; cualquiera puede cambiar la fase.
- Sin persistencia; se pierde al reiniciar.
- `tokens` es JSON libre, sin validación.
- El proyector usa `localStorage` como fuente de verdad.

### 10.2 Propuesta

**`table_sessions`** (o `table_state` v2):

- `collection_id`, `campaign_id`, `session_id`, `scene_id`.
- `version` (optimistic locking).
- `phase`: `story|movement|combat|downtime|ended`.
- `grid`: `{visible, cell_cm, color, opacity, offset}`.
- `tokens`: `[{mini_id, actor_id, x, y, z, rot, size, label, color, visible, conditions}]`.
- `lighting`: `{mood, params, projector_payload}`.
- `audio`: `{track, volume, loop, crossfade}`.
- `projector`: `{image_url, map_id, effects}`.
- `updated_at`, `updated_by`.

**Realtime**:

- Supabase Realtime o SSE/WebSocket.
- Eventos: `token_placed`, `token_moved`, `phase_changed`, `scene_revealed`,
  `lore_committed`, `dice_rolled`, `narration_started`, `ambience_changed`.
- Canal por colección/campaña; auth; presencia.
- El proyector se suscribe; no usa `localStorage` como fuente de verdad.

**Capa de dispositivos**:

- `devices`: proyector, luces (Hue/WLED), altavoz (Sonos), cámara (webcam/PTZ), e-ink,
  giratorio, etc.
- `capabilities`: `on_off`, `set_color`, `set_brightness`, `play_audio`, `ptz`, `snapshot`.
- Comandos por cola; ack; estado; idempotencia; timeouts.
- MCP tools de alto nivel (`set_light`, `focus_camera`, `snapshot_table`), no APIs crudas.
- Seguridad: allowlist, límites, confirmación para acciones físicas, parada de emergencia.

---

## 11. Motor de coherencia

Es el diferenciador frente a “otro catálogo”. Los LLM generan bien; recuerdan mal. El sistema
debe recordar por ellos.

### 11.1 Memoria de campaña

- `sessions.recap`: resumen generado y editado.
- `events`: log append-only de lo que pasó.
- `canon_facts`: lo que es verdad.
- `plot_threads`: lo que está abierto.
- `secrets`: lo que aún no se reveló.
- `relationships`: cómo se llevan los actores.
- `timeline`: cuándo ocurrió.

### 11.2 Canon guard

Antes de commitear un hecho:

1. Buscar hechos con mismo `subject`+`predicate`.
2. Comparar `object`; detectar contradicción.
3. Comprobar estado de actores (muerto/vivo, facción, ubicación).
4. Comprobar timeline.
5. Devolver `conflicts[]` con fuentes y opciones:
   - rechazar,
   - actualizar el hecho anterior (retcon),
   - marcar como no canónico,
   - pedir aclaración.

### 11.3 Continuidad

- “¿Quién sabe qué?” por actor/visibilidad.
- “¿Qué hilos siguen abiertos?”.
- “¿Qué cambió desde la última sesión?”.
- “¿Qué minis se usaron y cuáles están libres?”.
- “¿Qué NPCs no han aparecido en N sesiones?”.
- “¿Qué pistas no se revelaron?”.

### 11.4 Recap y “what changed”

- Generar recap desde eventos + hechos + escenas, con citas.
- Guardarlo en `sessions.recap`; el humano edita.
- Generar diff: nuevos hechos, relaciones, secretos revelados, estados.
- Alimentar el context pack de la siguiente sesión.

### 11.5 Política de canon

Por campaña:

- `strict`: solo el humano commitea; la IA propone.
- `collaborative`: la IA propone; el humano aprueba en lote.
- `sandbox`: la IA puede escribir en una capa `apocrypha` sin afectar canon.
- `improvised`: se permite inventar, pero se marca como `table` y se revisa después.

Esto evita que un agente “invente” y contamine la campaña.

---

## 12. Seguridad y multi-tenant

### 12.1 Hallazgos críticos

1. **Fallback a la primera colección**: `api/services/db.py:95-109` y `132-136`.
   Si no hay usuario, `_resolve_scope(None)` devuelve la primera colección de la base.
   `api/routers/minis.py:126-128` permite lectura sin token. En un deploy público, esto
   filtra el catálogo del primer usuario.
2. **Service role**: la API usa `SUPABASE_SECRET_KEY` y salta RLS. La propiedad se comprueba
   a mano; un endpoint nuevo sin chequeo rompe el aislamiento.
3. **`table/state` sin auth**: cualquiera cambia la mesa.
4. **`agent/search` sin auth** y con datos demo.
5. **Sin rate limit, sin auditoría, sin idempotencia, sin scopes**.
6. **Prompt injection**: el lore importado puede contener instrucciones; si se inyecta tal cual
   en el prompt, el agente puede obedecerlas.

### 12.2 Medidas

- Eliminar el fallback; exigir `collection_id`/token; 401 si no hay auth.
- Para la web, usar JWT del usuario + RLS (no service role). Service role solo para jobs.
- `api_tokens` + scopes + auditoría + rate limit.
- OAuth 2.1 para MCP remoto; metadata de recurso; audience.
- Validación Pydantic estricta; límites de tamaño; sanitización Markdown/HTML.
- Delimitar datos importados; no interpretarlos como instrucciones; allowlist de tools.
- Confirmación humana para acciones destructivas o físicas.
- Backups cifrados; control de acceso; retención.
- Tests de aislamiento: usuario A no puede leer/escribir datos de B; token sin scope no puede
  controlar mesa; token expirado falla.

---

## 13. Integración con TTRPG-Assistant

Tienes dos proyectos complementarios:

- **MiniBase-Web**: inventario, fotos, lore, escenarios, importación, completitud.
- **TTRPG-Assistant**: personajes, dados, reglas, escenas, proyector, sonido, partidas guardadas,
  y ya construye un `GET /api/assistant/context` con estado de mesa, personajes, NPCs, tiradas,
  sonidos, biblioteca y notas del DM.

Eso es oro: **TTRPG-Assistant ya es un prototipo de “context pack” y de mesa viva**.
MiniBase debería ser la fuente de verdad de inventario/canon; TTRPG-Assistant, el runtime de
mesa. La integración natural es MCP:

- TTRPG-Assistant consume tools de MiniBase (`search_minis`, `get_context_pack`, `link_mini_actor`).
- MiniBase consume tools de TTRPG-Assistant (`roll_dice`, `get_initiative`, `update_hp`) o
  viceversa, según quién sea el “cerebro”.
- Un gateway MCP unifica ambos para el agente.

Decisión estratégica: ¿MiniBase es la plataforma y TTRPG-Assistant un módulo, o TTRPG-Assistant
es la app de mesa y MiniBase el servicio de datos? Recomiendo lo segundo para el MVP:
MiniBase = canon/inventario; TTRPG-Assistant = mesa. Luego se unifica la UI si hace falta.

Evita duplicar el modelo de personajes: hoy TTRPG-Assistant tiene `Character`, `Npc`, `Scene`,
`GameSave`; MiniBase tiene `rpg_profile` vacío. Define un dueño por entidad y sincroniza por IDs.

---

## 14. Roadmap por fases

Las duraciones son orientativas para un solo desarrollador; lo importante es el orden y el
criterio de “done”.

### Fase 0 — “MCP real y seguro” (1–2 semanas)

- Corregir aislamiento: eliminar fallback, exigir auth, tests A/B.
- `api_tokens` + scopes + `audit_log` + rate limit.
- Servidor MCP real en `/mcp` con el SDK oficial; 6 tools de lectura/escritura básica.
- Persistir `table_state` por colección; auth; versión.
- Generar schemas de tools; probar con MCP Inspector / Claude Desktop / Cursor.
- `get_context_pack` v0: resumen de colección + top minis + faltantes.

**Done**: un cliente MCP se conecta, lista tools, busca minis, lee una ficha, ve la mesa y
resuelve un faltante; usuario A no ve datos de B.

### Fase 1 — “Modelo de campaña y contexto” (3–4 semanas)

- Migraciones: `universes`, `entities`, `actors`, `campaigns`, `sessions`, `scenes`,
  `events`, `canon_facts`, `mini_actor_links`, `proposals`, `audit_log`.
- Context pack v1 por capas, con citas, audiencia y presupuesto.
- Búsqueda híbrida real + embeddings + backfill.
- CRUD de campaña/sesión/escena; cast desde minis disponibles; log de eventos.
- Completitud 2.0 + `PATCH` parcial + bulk API.
- Tools: `get_context_pack`, `search_canon`, `propose_lore`, `commit_lore`,
  `create_campaign`, `start_session`, `log_event`, `cast_scene`.

**Done**: un agente prepara y corre una one-shot con 5 minis reales, con canon citado y sin
contradecir hechos existentes.

### Fase 2 — “Mesa viva” (4–6 semanas)

- Realtime de mesa; proyector; tokens; luz; audio; SSE/WebSocket.
- Visión: captura guiada, embeddings de imagen, `identify`, `scan`, feedback.
- Voz: narración estructurada, TTS, perfiles, STT de comandos.
- Dispositivos: proyector, luces, altavoz, cámara.
- Tools: `place_token`, `move_token`, `set_phase`, `narrate`, `set_ambience`,
  `identify_mini`, `scan_table`, `device_command`.

**Done**: la cámara ve una mini, el agente la identifica, coloca el token, narra, cambia la
luz y el proyector se actualiza.

### Fase 3 — “Coherencia y escala” (continuo)

- Canon guard, contradicciones, retcon, timeline.
- Hilos/relojes/secretos; recap; “what changed”.
- Evals, observabilidad, costes, multiusuario, compartición.
- Export de dataset, active learning, fine-tuning.
- Integración plena con TTRPG-Assistant.

---

## 15. Métricas de éxito

| Área | Métrica | Objetivo inicial |
|---|---|---|
| Datos | % minis con 3+ vistas | > 60% |
| Datos | % minis con `size_category`/`grid_cells`/`role` | > 90% |
| Datos | % lore con resumen de 1–3 frases | > 80% |
| Datos | faltantes resueltos/semana | > 200 |
| Retrieval | recall@5 en consultas de prueba | > 0.85 |
| Retrieval | citas correctas | > 0.95 |
| Contexto | tokens por sesión | < 8k |
| Casting | escenas con minis 100% disponibles | > 95% |
| Visión | top-1 / top-5 | > 0.7 / > 0.9 |
| Visión | latencia de identificación | < 2 s |
| Coherencia | contradicciones por sesión | < 1 |
| Coherencia | ediciones humanas del recap | < 20% |
| Ops | latencia p95 de tools | < 1.5 s |
| Ops | cobertura de auditoría | 100% writes |

---

## 16. Primeros 10 pasos concretos

1. **Cerrar el agujero de aislamiento** en `db.py`/`minis.py`: sin token no hay datos;
   tests de usuario A vs B.
2. **Añadir `api_tokens`, scopes, `audit_log`, rate limit** y un middleware de auth para agentes.
3. **Montar `/mcp`** con el SDK oficial y 6 tools: `search_minis`, `get_mini`,
   `get_mini_dataset`, `get_missing_fields`, `resolve_missing_field`, `get_table_state`.
4. **Persistir `table_state`** por colección, con `version` y auth; retirar `_STATE`.
5. **`PATCH /api/minis/{id}` + `POST /api/minis/bulk`** con `dry_run`, `if_match`, `undo_token`.
6. **`search_documents` + embeddings**: backfill de lore y minis; reemplazar `/agent/search`.
7. **Migraciones de campaña**: `universes`, `actors`, `campaigns`, `sessions`, `scenes`,
   `events`, `canon_facts`, `mini_actor_links`.
8. **`get_context_pack` v1** con capas, citas, audiencia y presupuesto.
9. **Flujo de captura de 3+ vistas** y embeddings de imagen; `identify` + `feedback`.
10. **Narración + TTS** y primer adaptador de dispositivo (proyector o luces).

---

## 17. Decisiones que debes tomar

1. **¿MiniBase es la plataforma o el servicio de datos?** Si es la plataforma, absorbe
   campaña/sesión/reglas. Si es el servicio, TTRPG-Assistant sigue siendo la mesa.
2. **¿TTRPG-Assistant se integra o se reemplaza?** Recomiendo integrarlo; ya tiene dados,
   reglas, escenas, saves y proyector.
3. **¿Sistema de reglas primero?** D&D 5e, Pathfinder, Warhammer, genérico... El modelo
   `rpg_profile.stats JSONB` es flexible, pero los agentes necesitan un schema por sistema.
4. **¿Local-first o cloud-first?** Para MCP remoto necesitas HTTPS estable; para mesa local,
   stdio + SQLite puede ser más rápido y privado. Puedes soportar ambos.
5. **¿Política de canon por defecto?** `collaborative` es un buen equilibrio.
6. **¿Visión on-device o server?** On-device para privacidad/latencia; server para batch.
7. **¿Presupuesto de TTS/embeddings?** Define límites por sesión y caché.
8. **¿Multiusuario/compartir?** Si hay jugadores, necesitas visibilidad GM/players y tokens
   por rol.

---

## 18. Conclusión

MiniBase-Web tiene una base excelente: modelo de inventario, importación robusta, fotos
multi-vista, escenarios y un inbox de completitud. Lo que falta no es “más CRUD”; es la capa
que convierte esos datos en **conocimiento de campaña** y en **acciones seguras** para agentes.

La secuencia correcta es:

1. **Seguridad y contrato MCP** (sin esto, nada se puede exponer).
2. **Modelo de campaña/actor/canon** (sin esto, no hay coherencia).
3. **Context pack + búsqueda real** (sin esto, el agente no sabe qué mirar).
4. **Mesa viva + visión + voz + hardware** (sin esto, no hay juego asistido).
5. **Tabla tipo Excel y deploy** (son la guinda, no el pastel).

Si haces solo una cosa este mes, que sea el **context pack v1** con campaña/actores/hechos
canónicos y citas. Es lo que ningún catálogo tiene y lo que cualquier agente de rol necesita
para narrar sin inventar contradicciones.
