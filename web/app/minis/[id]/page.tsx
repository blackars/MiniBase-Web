"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { toWebP } from "../../../lib/optimize";

// MB-5: detalle real de una mini. Reutiliza los patrones de la home
// (token en localStorage["mb_session"], sign -> Cloudinary -> complete,
// payload completo en PUT) sin duplicar secretos: todo pasa por la API.
const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const TYPES = ["mini", "scenery", "token", "tile", "prop"];
const SIZE_CATEGORIES = ["tiny", "small", "medium", "large", "huge", "gargantuan"];
const PAINT_STATES = ["sin_pintar", "base", "avanzado", "terminada"];
// Las 13 vistas canónicas del schema (README / migración 003).
const CANONICAL_13 = ["frontal", "black_background", "white_background", "lateral_1",
  "lateral_2", "back_view", "top_view", "bottom_view", "close_up", "isometric",
  "model_3d", "video_gif", "other"];
const VIDEO_VIEWS = ["model_3d", "video_gif"];
const REF_VIEWS = ["render_3d", "concept_art", "paint_reference"];
const EXTRA_VIEWS = ["size_comparison", "wip", "packaging"];
const UPLOAD_VIEWS = [...CANONICAL_13, ...REF_VIEWS, ...EXTRA_VIEWS];

const EMPTY = { name: "", type: "mini", quantity: 1, shape: "", bioform: "", material: "",
  main_color: "", secondary_color: "", weight_g: "", height_mm: "", radius_of_base_mm: "",
  diameter_mm: "", scale: "28mm", tags: "", designer: "", painted_by: "", label: "",
  lore_is_canon: "", story: "", comment: "", character_origin: "", year: "",
  code_or_reference: "", url: "", system: "", faction: "", universe: "",
  size_category: "", paint_status: "", aliases: "", grid_cells: 1, role: "",
  play_count: 0, is_favorite: "" };

function errText(j: any, status: number) {
  const d = j?.detail;
  if (typeof d === "string" && d) return d;
  if (Array.isArray(d) && d.length)
    return d.map((e: any) => `${(e.loc || []).join(".")}: ${e.msg}`).join(" | ");
  if (d && typeof d === "object") return JSON.stringify(d);
  return String(status);
}

// Mismo canon de tags que la home: reutilizado aquí para no divergir.
function canonTag(s: string) {
  const c = s.replace(/\s+/g, " ").trim();
  if (!c) return "";
  return c.split(" ").map(w => {
    if (w === w.toUpperCase() && w.length <= 4) return w;
    if (w.includes("-")) return w.split("-").map(p => p.charAt(0).toUpperCase() + p.slice(1).toLowerCase()).join("-");
    return w.charAt(0).toUpperCase() + w.slice(1).toLowerCase();
  }).join(" ");
}

function worldName(v: any): string {
  if (!v) return "";
  if (typeof v === "string") return v;
  if (typeof v === "object") return String(v.name || v.slug || "");
  return "";
}

function universeName(m: any): string {
  return worldName(m?.universe) || worldName(m?.system) || "";
}
function factionNames(m: any): string[] {
  const out: string[] = [];
  const add = (s: string) => { if (s && !out.includes(s)) out.push(s); };
  add(worldName(m?.faction));
  for (const f of m?.factions || []) add(worldName(f));
  return out;
}

// PUT reemplaza (no mergea): el payload sale completo desde el formulario,
// que se precarga con TODOS los campos de la mini actual. Universo/facción
// van por nombre (el backend los resuelve por slug, idempotente), y se
// conservan collection_id y stats originales.
function toPayload(f: any, orig: any) {
  const num = (v: any) => (v === "" || v == null ? null : Number(v));
  const tags: string[] = [];
  for (const t of String(f.tags || "").split(",")) {
    const c = canonTag(t);
    if (c && !tags.includes(c)) tags.push(c);
  }
  const aliases: string[] = [];
  for (const a of String(f.aliases || "").split(",")) {
    const c = a.trim();
    if (c && !aliases.includes(c)) aliases.push(c);
  }
  return { collection_id: orig?.collection_id || "default", name: f.name, type: f.type,
    quantity: Number(f.quantity) || 1,
    shape: f.shape || null, bioform: f.bioform || null, material: f.material || null,
    main_color: f.main_color || null, secondary_color: f.secondary_color || null,
    weight_g: num(f.weight_g), height_mm: num(f.height_mm),
    radius_of_base_mm: num(f.radius_of_base_mm), diameter_mm: num(f.diameter_mm),
    scale: f.scale || "28mm", tags,
    designer: f.designer || null, painted_by: f.painted_by || null, story: f.story || null,
    comment: f.comment || null,
    label: f.label || null, lore_is_canon: f.lore_is_canon === "" ? null : f.lore_is_canon === "true",
    character_origin: f.character_origin || null, year: f.year || null,
    code_or_reference: f.code_or_reference || null, url: f.url || null,
    system: f.system || null, faction: f.faction || null,
    universe: f.universe || null, stats: orig?.stats && typeof orig.stats === "object" ? orig.stats : {},
    size_category: f.size_category || null, paint_status: f.paint_status || null, aliases,
    grid_cells: Number(f.grid_cells) || 1, role: f.role || null,
    play_count: Number(f.play_count) || 0,
    is_favorite: f.is_favorite === "" ? null : f.is_favorite === "true" };
}

function fromRec(m: any) {
  return { ...EMPTY, ...m,
    name: m.name || "", type: m.type || "mini", quantity: m.quantity ?? 1,
    tags: Array.isArray(m.tags) ? m.tags.join(", ") : (m.tags || ""),
    aliases: Array.isArray(m.aliases) ? m.aliases.join(", ") : (m.aliases || ""),
    lore_is_canon: m.lore_is_canon == null ? "" : String(m.lore_is_canon),
    is_favorite: m.is_favorite == null ? "" : String(m.is_favorite),
    grid_cells: m.grid_cells ?? 1, play_count: m.play_count ?? 0,
    weight_g: m.weight_g ?? "", height_mm: m.height_mm ?? "",
    radius_of_base_mm: m.radius_of_base_mm ?? "", diameter_mm: m.diameter_mm ?? "",
    scale: m.scale || "28mm",
    universe: universeName(m), faction: factionNames(m)[0] || "",
    system: worldName(m.system) };
}

function validateForm(f: any): Record<string, string> {
  const e: Record<string, string> = {};
  if (!String(f.name || "").trim()) e.name = "El nombre es obligatorio.";
  const q = Number(f.quantity);
  if (!Number.isInteger(q) || q < 1) e.quantity = "Cantidad entera ≥ 1.";
  const nonNeg = (k: string, label: string) => {
    if (f[k] === "" || f[k] == null) return;
    const n = Number(f[k]);
    if (!Number.isFinite(n) || n < 0) e[k] = `${label} debe ser un número ≥ 0.`;
  };
  nonNeg("weight_g", "Peso"); nonNeg("height_mm", "Altura");
  nonNeg("radius_of_base_mm", "Peana"); nonNeg("diameter_mm", "Diámetro");
  const gc = Number(f.grid_cells);
  if (!Number.isInteger(gc) || gc < 1 || gc > 10) e.grid_cells = "Celdas de rejilla: entero entre 1 y 10.";
  const pc = Number(f.play_count);
  if (!Number.isInteger(pc) || pc < 0) e.play_count = "Partidas jugadas: entero ≥ 0.";
  const colorOk = (v: any) => /^[A-Za-zÁÉÍÓÚÜÑáéíóúüñ' -]{1,40}$/.test(String(v || "").trim());
  if (f.main_color && !colorOk(f.main_color)) e.main_color = "Color principal: solo letras, espacios y guiones (máx. 40).";
  if (f.secondary_color && !colorOk(f.secondary_color)) e.secondary_color = "Color secundario: solo letras, espacios y guiones (máx. 40).";
  if (f.year && !/^\d{3,4}([/-]\d{2,4})?$/.test(String(f.year).trim())) e.year = "Año: 4 dígitos (p. ej. 2021).";
  if (f.url) {
    try {
      const u = new URL(String(f.url).trim());
      if (!["http:", "https:"].includes(u.protocol)) e.url = "La URL debe empezar por http:// o https://";
    } catch { e.url = "La URL no es válida."; }
  }
  return e;
}

type LoadError = { kind: "notfound" | "server" | "network" | "invalid"; msg: string } | null;

const sinDato = (v: any) => (v === null || v === undefined || v === "" ? "Sin dato" : String(v));
const boolTxt = (v: any) => (v === null || v === undefined || v === "" ? "Sin dato" : v === true || v === "true" ? "Sí" : "No");

// Oculta el embedding crudo salvo demanda explícita (visor y descarga).
function sanitizeDataset(ds: any, showEmb: boolean): any {
  if (showEmb || ds == null) return ds;
  const walk = (v: any): any => {
    if (Array.isArray(v)) return v.map(walk);
    if (v && typeof v === "object") {
      const out: any = {};
      for (const [k, val] of Object.entries(v)) {
        if (k === "embedding" && Array.isArray(val))
          out[k] = `[vector de ${val.length} dimensiones — oculto]`;
        else out[k] = walk(val);
      }
      return out;
    }
    return v;
  };
  return walk(ds);
}
function embeddingInfo(ds: any): { len: number } | null {
  const emb = ds?.embedding ?? ds?.ficha?.embedding;
  return Array.isArray(emb) && emb.length ? { len: emb.length } : null;
}

const TABS = [
  { k: "ficha", label: "Ficha" }, { k: "lore", label: "Lore" },
  { k: "imagenes", label: "Imágenes" }, { k: "dataset", label: "Dataset" },
  { k: "faltantes", label: "Faltantes" },
] as const;
type Tab = typeof TABS[number]["k"];

export default function MiniDetail({ params }: { params: { id: string } }) {
  const rawId = String(params?.id || "");
  const idOk = /^[A-Za-z0-9_.-]{1,128}$/.test(rawId) && !rawId.includes("..");
  const encId = encodeURIComponent(rawId);

  const [token, setToken] = useState("");
  const [tokenReady, setTokenReady] = useState(false);
  const [mini, setMini] = useState<any>(null);
  const [gal, setGal] = useState<any>(null);
  const [dataset, setDataset] = useState<any>(null);
  const [missing, setMissing] = useState<any[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<LoadError>(null);
  const [sectionErr, setSectionErr] = useState<Record<string, string>>({});
  const [tab, setTab] = useState<Tab>("ficha");
  const [reloadKey, setReloadKey] = useState(0);

  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState<any>(EMPTY);
  const [formErrors, setFormErrors] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [saveMsg, setSaveMsg] = useState("");

  const [galMsg, setGalMsg] = useState("");
  const [busyView, setBusyView] = useState("");
  const fileRef = useRef<HTMLInputElement>(null);
  const pendingView = useRef("");

  const [missVals, setMissVals] = useState<any>({});
  const [missBusy, setMissBusy] = useState("");
  const [missMsg, setMissMsg] = useState("");
  const [missErr, setMissErr] = useState<Record<string, string>>({});

  const [showEmb, setShowEmb] = useState(false);
  const [dsMsg, setDsMsg] = useState("");

  const auth = useCallback((extra: any = {}) =>
    token ? { ...extra, Authorization: `Bearer ${token}` } : { ...extra }, [token]);

  // Token: mismo sitio que la home. Sin token = modo lectura.
  useEffect(() => {
    try {
      const raw = localStorage.getItem("mb_session");
      const s = raw ? JSON.parse(raw) : null;
      setToken(s?.access_token || "");
    } catch { setToken(""); }
    setTokenReady(true);
  }, []);

  const fetchJson = useCallback(async (path: string, opts: any, signal: AbortSignal) => {
    const r = await fetch(`${API}${path}`, { ...opts, signal });
    const j = await r.json().catch(() => ({}));
    if (r.status === 401) { window.location.href = "/"; }
    return { status: r.status, ok: r.ok, json: j };
  }, []);

  // Carga paralela con cleanup: al cambiar el id se aborta lo anterior y se
  // limpian los datos, para no mostrar nunca otra mini.
  useEffect(() => {
    if (!tokenReady) return;
    if (!idOk) {
      setError({ kind: "invalid", msg: `Identificador de mini no válido: «${rawId}»` });
      setLoading(false);
      return;
    }
    const ctrl = new AbortController();
    const sig = ctrl.signal;
    setLoading(true); setError(null); setSectionErr({});
    setMini(null); setGal(null); setDataset(null); setMissing(null);
    setEditing(false); setSaveMsg(""); setGalMsg(""); setMissMsg("");
    (async () => {
      const H = token ? { Authorization: `Bearer ${token}` } : {};
      const one = (path: string, headers: any = H) =>
        fetchJson(path, { headers }, sig)
          .then(r => ({ ...r, network: false }))
          .catch((e: any) => e?.name === "AbortError" ? null :
            ({ status: 0, ok: false, json: {}, network: true }));
      const [mRes, iRes, dRes, fRes] = await Promise.all([
        one(`/api/minis/${encId}`),
        one(`/api/images/by-mini/${encId}`),
        one(`/api/minis/${encId}/dataset`),
        token ? one(`/api/agent/missing?mini_id=${encId}&limit=100`) : Promise.resolve(undefined),
      ]);
      if (sig.aborted) return;
      // Mini es la fuente de verdad de la página.
      if (mRes && mRes.network) { setError({ kind: "network", msg: "No se pudo contactar con el servidor. Comprueba tu conexión y reintenta." }); }
      else if (mRes && mRes.status === 404) { setError({ kind: "notfound", msg: "No existe ninguna mini con ese id." }); }
      else if (mRes && !mRes.ok) { setError({ kind: "server", msg: `El servidor devolvió ${mRes.status}: ${errText(mRes.json, mRes.status)}` }); }
      else if (mRes) { setMini(mRes.json); setForm(fromRec(mRes.json)); }
      const errs: Record<string, string> = {};
      if (iRes && iRes.ok) setGal(iRes.json);
      else if (iRes) errs.imagenes = iRes.network ? "Sin conexión al cargar las imágenes." : `Imágenes: error ${iRes.status}.`;
      if (dRes && dRes.ok) setDataset(dRes.json);
      else if (dRes) errs.dataset = dRes.network ? "Sin conexión al cargar el dataset." : `Dataset: error ${dRes.status}.`;
      if (token) {
        if (fRes && fRes.ok) setMissing(Array.isArray(fRes.json?.items) ? fRes.json.items : []);
        else if (fRes) errs.faltantes = fRes.network ? "Sin conexión al cargar los faltantes." : `Faltantes: error ${fRes.status}.`;
      }
      setSectionErr(errs);
      setLoading(false);
    })();
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rawId, tokenReady, reloadKey]);

  // ------------------------- Galería: subida / borrado -------------------------
  async function reloadImages() {
    try {
      const r = await fetch(`${API}/api/images/by-mini/${encId}`, { headers: auth() });
      if (r.status === 401) { window.location.href = "/"; return; }
      if (r.ok) setGal(await r.json());
    } catch { setGalMsg("Imagen guardada, pero no se pudo recargar la galería."); }
  }

  function pickFile(view: string) {
    if (!token) { setGalMsg("Inicia sesión para añadir imágenes."); return; }
    pendingView.current = view;
    fileRef.current?.click();
  }

  async function onFile(e: any) {
    const raw = e.target.files?.[0];
    const view = pendingView.current || "frontal";
    e.target.value = "";
    if (!raw || !mini) return;
    if (raw.size > 10 * 1024 * 1024) { setGalMsg("Máximo 10MB por foto."); return; }
    setBusyView(view); setGalMsg("Optimizando a WebP…");
    try {
      const f = await toWebP(raw);
      if (f.size > 10 * 1024 * 1024) { setGalMsg("Máximo 10MB por foto."); setBusyView(""); return; }
      setGalMsg("Firmando…");
      const qs = new URLSearchParams({ view_type: view, collection: "default",
        slug: mini.slug || "mini", user: "me" });
      const sRes = await fetch(`${API}/api/minis/${encId}/images/sign?${qs}`,
        { method: "POST", headers: auth() });
      const s = await sRes.json().catch(() => ({}));
      if (sRes.status === 401) { window.location.href = "/"; return; }
      if (!sRes.ok) throw new Error(errText(s, sRes.status));
      if (s.demo) throw new Error("Cloudinary sin configurar en el servidor.");
      setGalMsg("Subiendo…");
      const fd = new FormData();
      fd.append("file", f);
      fd.append("api_key", s.api_key);
      fd.append("timestamp", String(s.timestamp));
      fd.append("public_id", s.public_id);
      fd.append("folder", s.folder);
      fd.append("eager", s.eager);
      if (s.transformation) fd.append("transformation", s.transformation);
      fd.append("signature", s.signature);
      const up = await (await fetch(s.upload_url, { method: "POST", body: fd })).json();
      if (up.error) throw new Error(up.error.message);
      const webp = (up.eager && up.eager[0] && up.eager[0].secure_url) || up.secure_url;
      setGalMsg("Guardando…");
      const c = await fetch(`${API}/api/images/complete`, {
        method: "POST", headers: auth({ "Content-Type": "application/json" }),
        body: JSON.stringify({ miniature_id: mini.id, view_type: view,
          cloudinary_public_id: up.public_id, secure_url: webp,
          mime_type: "image/webp", file_size: f.size, width: up.width, height: up.height }),
      });
      const cj = await c.json().catch(() => ({}));
      if (c.status === 401) { window.location.href = "/"; return; }
      if (!c.ok) throw new Error(errText(cj, c.status));
      setGalMsg(`✓ Vista ${view} guardada.`);
      await reloadImages();
    } catch (err: any) {
      let m = String(err?.message || err);
      if (m.includes("missing permissions"))
        m += " → En Cloudinary: Settings → API Keys → tu clave → activa el permiso Upload.";
      setGalMsg(m);
    } finally { setBusyView(""); }
  }

  async function deleteImage(img: any) {
    if (!token) { setGalMsg("Inicia sesión para borrar imágenes."); return; }
    if (!confirm(`¿Borrar la imagen de la vista ${img.view_type || ""}?`)) return;
    setBusyView(img.view_type || ""); setGalMsg("");
    try {
      const r = await fetch(`${API}/api/images/${encodeURIComponent(img.id)}`,
        { method: "DELETE", headers: auth() });
      const j = await r.json().catch(() => ({}));
      if (r.status === 401) { window.location.href = "/"; return; }
      if (!r.ok) throw new Error(errText(j, r.status));
      setGal(g => g ? {
        ...g,
        photos: (g.photos || []).filter((x: any) => x.id !== img.id),
        references: (g.references || []).filter((x: any) => x.id !== img.id),
        videos: (g.videos || []).filter((x: any) => x.id !== img.id),
      } : g);
      if (j.cloudinary_deleted && !["ok", "not found"].includes(j.cloudinary_deleted))
        setGalMsg(`Borrada en MiniBase, pero la limpieza en Cloudinary devolvió: ${j.cloudinary_deleted}`);
    } catch (err: any) { setGalMsg(String(err?.message || err)); }
    finally { setBusyView(""); }
  }

  // Mapa vista -> imagen (primera) + extras (las demás).
  const { byView, extras, coverImg, photoCount } = useMemo(() => {
    const all = [...(gal?.photos || []), ...(gal?.references || []), ...(gal?.videos || [])];
    const map: Record<string, any> = {};
    const ex: any[] = [];
    for (const img of all) {
      const v = img.view_type || "other";
      if (CANONICAL_13.includes(v) && !map[v]) map[v] = img; else ex.push(img);
    }
    const cover = map["frontal"] ||
      (gal?.references || []).find((r: any) => r.view_type === "render_3d") ||
      (gal?.references || []).find((r: any) => r.view_type === "concept_art") ||
      (gal?.photos || [])[0] || all[0] || null;
    return { byView: map, extras: ex, coverImg: cover, photoCount: (gal?.photos || []).length };
  }, [gal]);

  // ------------------------------ Edición inline ------------------------------
  function openEdit() {
    if (!mini) return;
    setForm(fromRec(mini)); setFormErrors({}); setSaveMsg(""); setEditing(true);
    setTab("ficha");
  }

  async function saveEdit(ev: any) {
    ev.preventDefault();
    const errs = validateForm(form);
    setFormErrors(errs);
    if (Object.keys(errs).length) { setSaveMsg("Revisa los campos marcados."); return; }
    setSaving(true); setSaveMsg("");
    try {
      const r = await fetch(`${API}/api/minis/${encId}`, {
        method: "PUT", headers: auth({ "Content-Type": "application/json" }),
        body: JSON.stringify(toPayload(form, mini)),
      });
      const j = await r.json().catch(() => ({}));
      if (r.status === 401) { window.location.href = "/"; return; }
      if (!r.ok) {
        // Errores por campo si vienen de validación del servidor (422).
        if (Array.isArray(j?.detail)) {
          const fe: Record<string, string> = {};
          for (const d of j.detail) {
            const f = (d.loc || []).filter((x: any) => x !== "body").pop();
            if (f) fe[String(f)] = String(d.msg || "Inválido");
          }
          setFormErrors(fe);
        }
        setSaveMsg("Error al guardar: " + errText(j, r.status));
        return;
      }
      const updated = (j && typeof j === "object") ? { ...mini, ...j } : { ...mini, ...toPayload(form, mini) };
      setMini(updated); setForm(fromRec(updated));
      setEditing(false); setSaveMsg("✓ Cambios guardados.");
      // La edición puede cerrar huecos de la cola y el dataset queda viejo:
      // recarga ligera de ambos sin recargar la página.
      if (token) reloadMissing();
      reloadDataset();
    } catch {
      setSaveMsg("Error al guardar: sin conexión con el servidor.");
    } finally { setSaving(false); }
  }

  async function reloadDataset() {
    try {
      const r = await fetch(`${API}/api/minis/${encId}/dataset`, { headers: auth() });
      if (r.status === 401) { window.location.href = "/"; return; }
      if (r.ok) setDataset(await r.json());
    } catch {}
  }

  async function reloadMissing() {
    try {
      const r = await fetch(`${API}/api/agent/missing?mini_id=${encId}&limit=100`,
        { headers: auth() });
      if (r.status === 401) { window.location.href = "/"; return; }
      const j = await r.json().catch(() => ({}));
      if (r.ok) setMissing(Array.isArray(j.items) ? j.items : []);
    } catch {}
  }

  // -------------------------------- Faltantes --------------------------------
  async function resolveMissing(m: any) {
    const v = missVals[m.id];
    if (v === undefined || String(v).trim() === "") {
      setMissErr(prev => ({ ...prev, [m.id]: "Escribe un valor antes de guardar." }));
      return;
    }
    setMissBusy(m.id); setMissErr(prev => ({ ...prev, [m.id]: "" }));
    try {
      const r = await fetch(`${API}/api/agent/missing/${encodeURIComponent(m.id)}/resolve`, {
        method: "POST", headers: auth({ "Content-Type": "application/json" }),
        body: JSON.stringify({ value: v }),
      });
      const j = await r.json().catch(() => ({}));
      if (r.status === 401) { window.location.href = "/"; return; }
      if (!r.ok) { setMissErr(prev => ({ ...prev, [m.id]: "Error: " + errText(j, r.status) })); return; }
      setMissing(prev => (prev || []).filter(x => x.id !== m.id));
      setMissVals(prev => { const n = { ...prev }; delete n[m.id]; return n; });
      if (j.mini && typeof j.mini === "object") setMini((cur: any) => cur ? { ...cur, ...j.mini } : j.mini);
      setMissMsg(`✓ ${m.field_name} resuelto${j.mini?.completeness_score != null ? ` (completitud ${j.mini.completeness_score}%)` : ""}.`);
    } catch {
      setMissErr(prev => ({ ...prev, [m.id]: "Error: sin conexión con el servidor." }));
    } finally { setMissBusy(""); }
  }

  // --------------------------------- Dataset ---------------------------------
  const dsShown = useMemo(() => sanitizeDataset(dataset, showEmb), [dataset, showEmb]);
  const embInfo = embeddingInfo(dataset);

  async function copyDataset() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(dsShown, null, 2));
      setDsMsg("✓ JSON copiado al portapapeles.");
    } catch { setDsMsg("No se pudo copiar (permiso del navegador)."); }
  }
  function downloadDataset() {
    const blob = new Blob([JSON.stringify(dsShown, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url; a.download = `mini-${encId}-dataset.json`;
    document.body.appendChild(a); a.click(); a.remove();
    URL.revokeObjectURL(url);
    setDsMsg("✓ Descarga iniciada.");
  }

  // --------------------------------- Render ---------------------------------
  const inp = "bg-zinc-900 border border-zinc-800 rounded px-3 py-2 outline-none w-full text-sm focus-visible:ring-2 focus-visible:ring-white";
  const lbl = "text-xs text-zinc-400 mb-1 block";
  const set = (k: string) => (e: any) => setForm({ ...form, [k]: e.target.value });
  const fieldErr = (k: string) => formErrors[k] ?
    <span className="text-xs text-red-400 mt-1 block" role="alert">{formErrors[k]}</span> : null;

  const universesTxt = universeName(mini);
  const factionsTxt = mini ? factionNames(mini) : [];
  const completeness = mini?.completeness_score ?? null;

  if (!tokenReady || loading) return (
    <main className="p-6 max-w-5xl mx-auto mb-sharp" aria-busy="true">
      <p className="text-zinc-500 text-sm mb-4">Cargando mini…</p>
      <div className="flex gap-4 flex-wrap">
        <div className="w-40 h-40 bg-zinc-900 animate-pulse" />
        <div className="flex-1 min-w-[220px] space-y-2">
          <div className="h-6 bg-zinc-900 animate-pulse w-1/2" />
          <div className="h-4 bg-zinc-900 animate-pulse w-3/4" />
          <div className="h-4 bg-zinc-900 animate-pulse w-2/3" />
        </div>
      </div>
      <div className="grid grid-cols-3 sm:grid-cols-4 gap-2 mt-6">
        {CANONICAL_13.slice(0, 8).map(v => <div key={v} className="aspect-square bg-zinc-900 animate-pulse" />)}
      </div>
    </main>);

  if (error || !mini) {
    const e = error || ({ kind: "notfound", msg: "No existe ninguna mini con ese id." } as LoadError);
    return (
      <main className="p-6 max-w-3xl mx-auto mb-sharp">
        <a href="/" className="text-zinc-400 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-white">← Volver a la galería</a>
        <h1 className="text-2xl font-bold mt-4">
          {e!.kind === "notfound" ? "Mini no encontrada" : e!.kind === "network" ? "Sin conexión" :
           e!.kind === "invalid" ? "Identificador no válido" : "Error del servidor"}
        </h1>
        <p className="text-zinc-400 text-sm mt-2" role="alert">{e!.msg}</p>
        <p className="text-zinc-600 text-xs mt-1">Id: {rawId}</p>
        <div className="flex gap-2 mt-4">
          {(e!.kind === "network" || e!.kind === "server") && (
            <button onClick={() => setReloadKey(k => k + 1)}
              className="bg-white text-black rounded px-4 py-2 font-semibold text-sm focus-visible:ring-2 focus-visible:ring-white">
              Reintentar
            </button>)}
          <a href="/" className="bg-zinc-800 border border-zinc-700 rounded px-4 py-2 text-sm focus-visible:ring-2 focus-visible:ring-white">Ir a la galería</a>
        </div>
      </main>);
  }

  const tags: string[] = Array.isArray(mini.tags) ? mini.tags : [];
  const fichaRows: [string, string][] = [
    ["Forma (shape)", sinDato(mini.shape)],
    ["Bioforma", sinDato(mini.bioform)],
    ["Material", sinDato(mini.material)],
    ["Color principal", sinDato(mini.main_color)],
    ["Color secundario", sinDato(mini.secondary_color)],
    ["Peso", mini.weight_g == null ? "Sin dato" : `${mini.weight_g} g`],
    ["Altura", mini.height_mm == null ? "Sin dato" : `${mini.height_mm} mm`],
    ["Peana (radio base)", mini.radius_of_base_mm == null ? "Sin dato" : `${mini.radius_of_base_mm} mm`],
    ["Diámetro", mini.diameter_mm == null ? "Sin dato" : `${mini.diameter_mm} mm`],
    ["Escala", sinDato(mini.scale)],
    ["Tamaño (size_category)", sinDato(mini.size_category)],
    ["Estado de pintura", sinDato(mini.paint_status)],
    ["Celdas de rejilla", sinDato(mini.grid_cells)],
    ["Rol en escena", sinDato(mini.role)],
    ["Partidas jugadas", sinDato(mini.play_count ?? 0)],
    ["Favorita", boolTxt(mini.is_favorite)],
    ["Cantidad", sinDato(mini.quantity ?? 1)],
    ["Sistema / universo", sinDato(universesTxt)],
    ["Facción", factionsTxt.length ? factionsTxt.join(", ") : "Sin dato"],
    ["Alias", Array.isArray(mini.aliases) && mini.aliases.length ? mini.aliases.join(", ") : "Sin dato"],
  ];
  const loreRows: [string, any][] = [
    ["Diseñador", sinDato(mini.designer)],
    ["Pintada por", sinDato(mini.painted_by)],
    ["Marca / sello (label)", sinDato(mini.label)],
    ["Origen del personaje", sinDato(mini.character_origin)],
    ["Año", sinDato(mini.year)],
    ["Referencia / código", sinDato(mini.code_or_reference)],
    ["Lore canónico", boolTxt(mini.lore_is_canon)],
  ];

  const tileImg = (img: any, small = false) => (
    <div key={img.id} className="relative group">
      <a href={img.secure_url} target="_blank" rel="noreferrer"
        aria-label={`Abrir imagen ${img.view_type || ""} de ${mini.name} en tamaño completo`}>
        <img src={img.secure_url} alt={`${mini.name} — vista ${img.view_type || "sin etiqueta"}`}
          width={img.width || 800} height={img.height || 800} loading="lazy"
          className="w-full aspect-square object-cover rounded bg-zinc-800" />
      </a>
      <span className="absolute top-1 left-1 text-[10px] bg-black/70 rounded px-1 py-0.5">{img.view_type}{img.backup_url ? " 💾" : ""}</span>
      {token && (
        <button onClick={() => deleteImage(img)} aria-label={`Borrar imagen ${img.view_type || ""}`}
          className="absolute top-1 right-1 text-[10px] bg-red-950/90 rounded px-1.5 py-0.5 focus-visible:ring-2 focus-visible:ring-white">✕</button>)}
      {small && <span className="sr-only">extra</span>}
    </div>);

  return (
    <main className="p-4 sm:p-6 max-w-5xl mx-auto mb-sharp">
      <a href="/" className="text-zinc-400 text-sm focus-visible:outline focus-visible:outline-2 focus-visible:outline-white">← Volver a la galería</a>

      {!token && (
        <div className="mt-3 bg-zinc-900 border border-zinc-800 rounded p-3 flex items-center gap-3 flex-wrap" role="note">
          <p className="text-xs text-zinc-400 flex-1 min-w-[200px]">Estás en modo lectura. Inicia sesión para editar, subir imágenes y resolver faltantes.</p>
          <a href="/" className="bg-white text-black rounded px-3 py-1.5 text-xs font-semibold focus-visible:ring-2 focus-visible:ring-white">Iniciar sesión</a>
        </div>)}

      {/* Cabecera */}
      <header className="flex gap-4 mt-4 flex-wrap">
        <div className="w-40 h-40 sm:w-52 sm:h-52 shrink-0 bg-zinc-900 border border-zinc-800 overflow-hidden">
          {coverImg?.secure_url ? (
            <img src={coverImg.secure_url} alt={`Portada de ${mini.name}`}
              width={coverImg.width || 800} height={coverImg.height || 800}
              className="w-full h-full object-cover" />) : (
            <div className="w-full h-full flex items-center justify-center text-5xl" aria-hidden="true">
              {mini.type === "scenery" ? "🏰" : mini.type === "token" ? "🪙" : "🐉"}</div>)}
        </div>
        <div className="flex-1 min-w-[220px]">
          <h1 className="text-2xl sm:text-3xl font-bold flex items-center gap-2 flex-wrap">
            {mini.name}
            {mini.is_favorite === true && <span aria-label="Favorita" title="Favorita">★</span>}
          </h1>
          <p className="text-sm text-zinc-400 mt-1">
            <span className="bg-zinc-900 border border-zinc-700 rounded px-2 py-0.5 text-xs">{sinDato(mini.type)}</span>
            {universesTxt && <> · {universesTxt}</>}
            {factionsTxt.length > 0 && <> · {factionsTxt.join(", ")}</>}
            {mini.quantity != null && <> · x{mini.quantity}</>}
          </p>
          {tags.length > 0 && (
            <div className="flex gap-1 mt-2 flex-wrap">
              {tags.map((t: string) => <span key={t} className="tag-pill text-xs rounded-full px-2 py-1 border bg-zinc-900 border-zinc-700">{t}</span>)}
            </div>)}
          {completeness != null && (
            <div className="mt-3 max-w-sm">
              <p className="text-xs text-zinc-400">Completitud: <span className="text-emerald-400 font-semibold">{completeness}%</span></p>
              <div className="h-1.5 bg-zinc-800 rounded mt-1" role="progressbar" aria-valuenow={completeness} aria-valuemin={0} aria-valuemax={100} aria-label="Puntuación de completitud">
                <div className="h-1.5 bg-emerald-400 rounded" style={{ width: `${Math.min(100, Math.max(0, completeness))}%` }} />
              </div>
            </div>)}
          <div className="flex gap-2 mt-4 flex-wrap">
            {token ? (
              <button onClick={openEdit} aria-expanded={editing}
                className="bg-white text-black rounded px-4 py-2 font-semibold text-sm focus-visible:ring-2 focus-visible:ring-white">
                {editing ? "Editando…" : "Editar"}
              </button>) : (
              <a href="/" className="bg-white text-black rounded px-4 py-2 font-semibold text-sm focus-visible:ring-2 focus-visible:ring-white">Iniciar sesión para editar</a>)}
            <button onClick={() => setTab("imagenes")}
              className="bg-zinc-800 border border-zinc-700 rounded px-4 py-2 text-sm focus-visible:ring-2 focus-visible:ring-white">
              Imágenes ({photoCount}/13{gal?.cv_ready ? " · CV-ready ✓" : ""})
            </button>
            {missing && missing.length > 0 && (
              <button onClick={() => setTab("faltantes")}
                className="bg-zinc-800 border border-amber-800 text-amber-300 rounded px-4 py-2 text-sm focus-visible:ring-2 focus-visible:ring-white">
                {missing.length} faltante{missing.length === 1 ? "" : "s"}
              </button>)}
          </div>
          {saveMsg && <p className={`text-xs mt-2 ${saveMsg.startsWith("✓") ? "text-emerald-400" : "text-amber-400"}`} role="status">{saveMsg}</p>}
        </div>
      </header>

      {/* Edición inline */}
      {editing && token && (
        <form onSubmit={saveEdit} className="bg-zinc-950 border border-zinc-800 rounded p-4 sm:p-5 mt-5" aria-label="Editar mini">
          <h2 className="text-lg font-bold">Editar {mini.name}</h2>
          <p className="text-xs text-zinc-500 mb-3">El guardado reemplaza la ficha completa: los campos que no toques se conservan.</p>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div className="sm:col-span-2"><label className={lbl} htmlFor="f-name">Nombre *</label>
              <input id="f-name" className={inp} value={form.name} onChange={set("name")} />{fieldErr("name")}</div>
            <div><label className={lbl} htmlFor="f-type">Tipo</label>
              <select id="f-type" className={inp} value={form.type} onChange={set("type")}>{TYPES.map(t => <option key={t} value={t}>{t}</option>)}</select></div>
            <div><label className={lbl} htmlFor="f-qty">Cantidad</label>
              <input id="f-qty" type="number" min={1} className={inp} value={form.quantity} onChange={set("quantity")} />{fieldErr("quantity")}</div>
            <div><label className={lbl} htmlFor="f-shape">Forma (shape)</label><input id="f-shape" className={inp} value={form.shape} onChange={set("shape")} /></div>
            <div><label className={lbl} htmlFor="f-bio">Bioforma</label><input id="f-bio" className={inp} value={form.bioform} onChange={set("bioform")} /></div>
            <div><label className={lbl} htmlFor="f-mat">Material</label><input id="f-mat" className={inp} value={form.material} onChange={set("material")} /></div>
            <div><label className={lbl} htmlFor="f-scale">Escala</label><input id="f-scale" className={inp} value={form.scale} onChange={set("scale")} /></div>
            <div><label className={lbl} htmlFor="f-c1">Color principal</label><input id="f-c1" className={inp} value={form.main_color} onChange={set("main_color")} />{fieldErr("main_color")}</div>
            <div><label className={lbl} htmlFor="f-c2">Color secundario</label><input id="f-c2" className={inp} value={form.secondary_color} onChange={set("secondary_color")} />{fieldErr("secondary_color")}</div>
            <div><label className={lbl} htmlFor="f-h">Altura mm</label><input id="f-h" type="number" step="any" min={0} className={inp} value={form.height_mm} onChange={set("height_mm")} />{fieldErr("height_mm")}</div>
            <div><label className={lbl} htmlFor="f-w">Peso g</label><input id="f-w" type="number" step="any" min={0} className={inp} value={form.weight_g} onChange={set("weight_g")} />{fieldErr("weight_g")}</div>
            <div><label className={lbl} htmlFor="f-base">Peana mm (radio)</label><input id="f-base" type="number" step="any" min={0} className={inp} value={form.radius_of_base_mm} onChange={set("radius_of_base_mm")} />{fieldErr("radius_of_base_mm")}</div>
            <div><label className={lbl} htmlFor="f-diam">Diámetro mm</label><input id="f-diam" type="number" step="any" min={0} className={inp} value={form.diameter_mm} onChange={set("diameter_mm")} />{fieldErr("diameter_mm")}</div>
            <div><label className={lbl} htmlFor="f-system">Sistema</label><input id="f-system" className={inp} value={form.system} onChange={set("system")} /></div>
            <div><label className={lbl} htmlFor="f-univ">Universo</label><input id="f-univ" className={inp} value={form.universe} onChange={set("universe")} /></div>
            <div><label className={lbl} htmlFor="f-fac">Facción</label><input id="f-fac" className={inp} value={form.faction} onChange={set("faction")} /></div>
            <div><label className={lbl} htmlFor="f-size">Tamaño</label>
              <select id="f-size" className={inp} value={form.size_category} onChange={set("size_category")}><option value="">—</option>{SIZE_CATEGORIES.map(s => <option key={s} value={s}>{s}</option>)}</select></div>
            <div><label className={lbl} htmlFor="f-paint">Pintura</label>
              <select id="f-paint" className={inp} value={form.paint_status} onChange={set("paint_status")}><option value="">—</option>{PAINT_STATES.map(s => <option key={s} value={s}>{s === "sin_pintar" ? "sin pintar" : s === "avanzado" ? "avanzado" : s === "terminada" ? "terminada" : s}</option>)}</select></div>
            <div><label className={lbl} htmlFor="f-grid">Celdas de rejilla</label><input id="f-grid" type="number" min={1} max={10} className={inp} value={form.grid_cells} onChange={set("grid_cells")} />{fieldErr("grid_cells")}</div>
            <div><label className={lbl} htmlFor="f-role">Rol en escena</label><input id="f-role" className={inp} value={form.role} onChange={set("role")} /></div>
            <div><label className={lbl} htmlFor="f-play">Partidas jugadas</label><input id="f-play" type="number" min={0} className={inp} value={form.play_count} onChange={set("play_count")} />{fieldErr("play_count")}</div>
            <div><label className={lbl} htmlFor="f-fav">Favorita</label>
              <select id="f-fav" className={inp} value={form.is_favorite} onChange={set("is_favorite")}><option value="">—</option><option value="true">Sí</option><option value="false">No</option></select></div>
            <div className="sm:col-span-2"><label className={lbl} htmlFor="f-tags">Tags (separados por comas)</label><input id="f-tags" className={inp} value={form.tags} onChange={set("tags")} /></div>
            <div className="sm:col-span-2"><label className={lbl} htmlFor="f-alias">Alias (separados por comas)</label><input id="f-alias" className={inp} value={form.aliases} onChange={set("aliases")} /></div>
            <div><label className={lbl} htmlFor="f-des">Diseñador</label><input id="f-des" className={inp} value={form.designer} onChange={set("designer")} /></div>
            <div><label className={lbl} htmlFor="f-pain">Pintada por</label><input id="f-pain" className={inp} value={form.painted_by} onChange={set("painted_by")} /></div>
            <div><label className={lbl} htmlFor="f-label">Marca / sello</label><input id="f-label" className={inp} value={form.label} onChange={set("label")} /></div>
            <div><label className={lbl} htmlFor="f-canon">Lore canónico</label>
              <select id="f-canon" className={inp} value={form.lore_is_canon} onChange={set("lore_is_canon")}><option value="">—</option><option value="true">Sí</option><option value="false">No</option></select></div>
            <div><label className={lbl} htmlFor="f-year">Año</label><input id="f-year" className={inp} value={form.year} onChange={set("year")} placeholder="2021" />{fieldErr("year")}</div>
            <div><label className={lbl} htmlFor="f-ref">Referencia / código</label><input id="f-ref" className={inp} value={form.code_or_reference} onChange={set("code_or_reference")} /></div>
            <div><label className={lbl} htmlFor="f-origin">Origen del personaje</label><input id="f-origin" className={inp} value={form.character_origin} onChange={set("character_origin")} /></div>
            <div><label className={lbl} htmlFor="f-url">URL de referencia</label><input id="f-url" className={inp} value={form.url} onChange={set("url")} />{fieldErr("url")}</div>
            <div className="sm:col-span-2"><label className={lbl} htmlFor="f-story">Historia / lore</label><textarea id="f-story" className={inp} rows={4} value={form.story} onChange={set("story")} /></div>
            <div className="sm:col-span-2"><label className={lbl} htmlFor="f-comment">Comentario</label><input id="f-comment" className={inp} value={form.comment} onChange={set("comment")} /></div>
          </div>
          <div className="flex gap-2 mt-4 flex-wrap">
            <button type="submit" disabled={saving} aria-label="Guardar cambios de la mini"
              className="bg-white text-black rounded px-4 py-2 font-semibold text-sm disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-white">
              {saving ? "Guardando…" : "Guardar"}</button>
            <button type="button" onClick={() => { setEditing(false); setForm(fromRec(mini)); setFormErrors({}); }}
              className="bg-zinc-800 border border-zinc-700 rounded px-4 py-2 text-sm focus-visible:ring-2 focus-visible:ring-white">Cancelar</button>
          </div>
        </form>)}

      {/* Tabs */}
      <div className="flex gap-1 mt-6 flex-wrap border-b border-zinc-800 pb-2" role="tablist" aria-label="Secciones de la mini">
        {TABS.map(t => (
          <button key={t.k} role="tab" id={`tab-${t.k}`} aria-selected={tab === t.k} aria-controls={`panel-${t.k}`}
            onClick={() => setTab(t.k)}
            className={`text-sm rounded px-3 py-1.5 border focus-visible:ring-2 focus-visible:ring-white ${tab === t.k ? "bg-white text-black font-semibold" : "bg-zinc-900 border-zinc-800 text-zinc-300"}`}>
            {t.label}{t.k === "faltantes" && missing && missing.length > 0 ? ` (${missing.length})` : ""}
          </button>))}
      </div>

      <section role="tabpanel" id={`panel-${tab}`} aria-labelledby={`tab-${tab}`} className="mt-4">
        {tab === "ficha" && (
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
            {fichaRows.map(([k, v]) => (
              <div key={k} className="bg-zinc-900 border border-zinc-800 rounded p-3">
                <span className="text-xs text-zinc-500 block mb-1">{k}</span>
                <span className={v === "Sin dato" ? "text-sm text-zinc-500" : "text-sm"}>{v}</span>
              </div>))}
          </div>)}

        {tab === "lore" && (
          <div className="space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-2">
              {loreRows.map(([k, v]) => (
                <div key={k} className="bg-zinc-900 border border-zinc-800 rounded p-3">
                  <span className="text-xs text-zinc-500 block mb-1">{k}</span>
                  <span className={String(v) === "Sin dato" ? "text-sm text-zinc-500" : "text-sm"}>{v}</span>
                </div>))}
              <div className="bg-zinc-900 border border-zinc-800 rounded p-3">
                <span className="text-xs text-zinc-500 block mb-1">URL</span>
                {mini.url ? <a href={mini.url} target="_blank" rel="noreferrer" className="text-sm text-emerald-400 underline break-all focus-visible:outline focus-visible:outline-2 focus-visible:outline-white">{mini.url}</a>
                  : <span className="text-sm text-zinc-500">Sin dato</span>}
              </div>
            </div>
            <div className="bg-zinc-900 border border-zinc-800 rounded p-3">
              <span className="text-xs text-zinc-500 block mb-1">Historia / lore (story)</span>
              {mini.story ? <p className="text-sm whitespace-pre-wrap">{mini.story}</p>
                : <p className="text-sm text-zinc-500">Sin dato</p>}
            </div>
            <div className="bg-zinc-900 border border-zinc-800 rounded p-3">
              <span className="text-xs text-zinc-500 block mb-1">Comentario</span>
              {mini.comment ? <p className="text-sm whitespace-pre-wrap">{mini.comment}</p>
                : <p className="text-sm text-zinc-500">Sin dato</p>}
            </div>
          </div>)}

        {tab === "imagenes" && (
          <div>
            {sectionErr.imagenes && <p className="text-sm text-amber-400 bg-zinc-900 border border-zinc-800 rounded p-3" role="alert">{sectionErr.imagenes}</p>}
            {!gal && !sectionErr.imagenes && <p className="text-sm text-zinc-500">Cargando galería…</p>}
            {gal && (<>
              <p className="text-xs text-zinc-400 mb-2">
                Fotos {photoCount}/13 {gal.cv_ready ? <span className="text-emerald-400">· CV-ready ✓</span> : <span className="text-zinc-500">· faltan {Math.max(0, 3 - photoCount)} para CV</span>}
                {" "}· Referencias (no entrenan): {(gal.references || []).length} · Vídeos: {(gal.videos || []).length}
              </p>
              <input ref={fileRef} type="file" accept="image/*" className="hidden" onChange={onFile}
                aria-label="Seleccionar archivo de imagen para subir" />
              <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
                {CANONICAL_13.map(v => {
                  const img = byView[v];
                  if (img) return tileImg(img);
                  return (
                    <div key={v} className="aspect-square bg-zinc-900 border border-dashed border-zinc-700 rounded flex flex-col items-center justify-center gap-2 p-2 text-center">
                      <span className="text-[11px] text-zinc-400 break-all">{v}</span>
                      {token ? (
                        <button onClick={() => pickFile(v)} disabled={busyView === v}
                          aria-label={`Añadir imagen para la vista ${v}`}
                          className="text-xs bg-zinc-800 border border-zinc-700 rounded px-2 py-1 disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-white">
                          {busyView === v ? "Subiendo…" : "＋ Añadir"}
                        </button>) : (
                        <span className="text-[10px] text-zinc-600">vacío</span>)}
                    </div>);
                })}
              </div>
              {extras.length > 0 && (
                <div className="mt-5">
                  <h3 className="text-sm font-bold text-zinc-300">Referencias y extras</h3>
                  <p className="text-xs text-zinc-500 mb-2">Render/concepto/referencia y tomas adicionales: no entrenan el CV.</p>
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">{extras.map((img: any) => tileImg(img, true))}</div>
                </div>)}
              {token && (
                <div className="flex gap-2 mt-4 items-center flex-wrap">
                  <span className="text-xs text-zinc-400">Añadir en otra vista:</span>
                  <label className="text-xs text-zinc-400">Vista
                    <select id="extra-view" className="ml-2 bg-zinc-900 border border-zinc-700 rounded px-2 py-1 text-xs text-zinc-200 focus-visible:ring-2 focus-visible:ring-white"
                      defaultValue="render_3d">
                      <optgroup label="Canónicas (13)">
                        {CANONICAL_13.map(v => <option key={v} value={v}>{v}</option>)}
                      </optgroup>
                      <optgroup label="Referencia (no entrena)">
                        {[...REF_VIEWS, ...EXTRA_VIEWS].map(v => <option key={v} value={v}>{v}</option>)}
                      </optgroup>
                    </select>
                  </label>
                  <button aria-label="Subir imagen a la vista seleccionada"
                    onClick={() => {
                      const sel = document.getElementById("extra-view") as HTMLSelectElement | null;
                      pickFile(sel?.value || "frontal");
                    }}
                    className="text-xs bg-zinc-800 border border-zinc-700 rounded px-3 py-1.5 focus-visible:ring-2 focus-visible:ring-white">
                    📷 Subir foto
                  </button>
                </div>)}
              {galMsg && <p className={`text-xs mt-3 ${galMsg.startsWith("✓") ? "text-emerald-400" : "text-amber-400"}`} role="status">{galMsg}</p>}
            </>)}
          </div>)}

        {tab === "dataset" && (
          <div>
            {sectionErr.dataset && <p className="text-sm text-amber-400 bg-zinc-900 border border-zinc-800 rounded p-3" role="alert">{sectionErr.dataset}</p>}
            {!dataset && !sectionErr.dataset && <p className="text-sm text-zinc-500">Cargando dataset…</p>}
            {dataset && (<>
              {embInfo && (
                <div className="bg-zinc-900 border border-zinc-800 rounded p-3 mb-3 flex items-center gap-3 flex-wrap">
                  <p className="text-xs text-zinc-400 flex-1 min-w-[200px]">
                    Incluye un embedding: <span className="text-zinc-200">vector de {embInfo.len} dimensiones</span>
                    {showEmb ? " (visible bajo demanda)." : " (oculto por defecto)."}
                  </p>
                  <button onClick={() => setShowEmb(s => !s)} aria-pressed={showEmb}
                    className="text-xs bg-zinc-800 border border-zinc-700 rounded px-3 py-1.5 focus-visible:ring-2 focus-visible:ring-white">
                    {showEmb ? "Ocultar embedding" : "Ver embedding"}
                  </button>
                </div>)}
              <div className="flex gap-2 mb-3 flex-wrap">
                <button onClick={copyDataset} aria-label="Copiar JSON del dataset al portapapeles"
                  className="text-xs bg-white text-black rounded px-3 py-1.5 font-semibold focus-visible:ring-2 focus-visible:ring-white">Copiar JSON</button>
                <button onClick={downloadDataset} aria-label="Descargar dataset como archivo JSON"
                  className="text-xs bg-zinc-800 border border-zinc-700 rounded px-3 py-1.5 focus-visible:ring-2 focus-visible:ring-white">Descargar .json</button>
                {dsMsg && <span className="text-xs text-emerald-400 self-center" role="status">{dsMsg}</span>}
              </div>
              <pre className="bg-zinc-950 border border-zinc-800 rounded p-3 text-[11px] leading-relaxed overflow-auto max-h-[520px]" tabIndex={0}
                aria-label="JSON del dataset de la mini">
                {JSON.stringify(dsShown, null, 2)}
              </pre>
            </>)}
          </div>)}

        {tab === "faltantes" && (
          <div>
            {!token ? (
              <div className="bg-zinc-900 border border-zinc-800 rounded p-4 text-center">
                <p className="text-sm text-zinc-400">Los campos faltantes solo se pueden ver y resolver con sesión iniciada.</p>
                <a href="/" className="inline-block mt-3 bg-white text-black rounded px-4 py-2 text-sm font-semibold focus-visible:ring-2 focus-visible:ring-white">Iniciar sesión</a>
              </div>) : (
              <>
                {sectionErr.faltantes && <p className="text-sm text-amber-400 bg-zinc-900 border border-zinc-800 rounded p-3 mb-3" role="alert">{sectionErr.faltantes}</p>}
                {missMsg && <p className="text-xs text-emerald-400 mb-3" role="status">{missMsg}</p>}
                {missing === null && !sectionErr.faltantes && <p className="text-sm text-zinc-500">Cargando faltantes…</p>}
                {missing && missing.length === 0 && (
                  <div className="bg-zinc-900 border border-emerald-900 rounded p-4 text-center">
                    <p className="text-sm text-emerald-300">✓ Sin campos faltantes en esta mini.</p>
                    <p className="text-xs text-zinc-500 mt-1">La ficha está completa según la cola de completitud.</p>
                  </div>)}
                <div className="space-y-2">
                  {(missing || []).map((m: any) => (
                    <div key={m.id} className="bg-zinc-900 border border-zinc-800 rounded p-3">
                      <p className="text-sm font-semibold">{m.field_name}
                        <span className="text-zinc-500 font-normal"> · {m.miniature_name || mini.name}</span></p>
                      {m.suggested_question && <p className="text-xs text-zinc-500 mt-0.5">{m.suggested_question}</p>}
                      <div className="flex gap-2 mt-2 flex-wrap sm:flex-nowrap">
                        <label className="sr-only" htmlFor={`miss-${m.id}`}>Valor para {m.field_name}</label>
                        <input id={`miss-${m.id}`} value={missVals[m.id] ?? ""}
                          onChange={e => setMissVals({ ...missVals, [m.id]: e.target.value })}
                          onKeyDown={e => e.key === "Enter" && resolveMissing(m)}
                          placeholder={m.field_name === "tags" ? "Fantasy, D&D" : "Escribe el valor…"}
                          className="flex-1 min-w-[160px] bg-zinc-950 border border-zinc-800 rounded px-3 py-1.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-white" />
                        <button onClick={() => resolveMissing(m)} disabled={missBusy === m.id}
                          aria-label={`Resolver faltante ${m.field_name}`}
                          className="bg-white text-black rounded px-3 py-1.5 text-sm font-semibold disabled:opacity-50 focus-visible:ring-2 focus-visible:ring-white">
                          {missBusy === m.id ? "Guardando…" : "Resolver"}
                        </button>
                      </div>
                      {missErr[m.id] && <p className="text-xs text-red-400 mt-1" role="alert">{missErr[m.id]}</p>}
                    </div>))}
                </div>
              </>)}
          </div>)}
      </section>

      <footer className="mt-8 text-[11px] text-zinc-600">
        MiniBase · detalle de mini · id {rawId}
      </footer>
    </main>);
}
