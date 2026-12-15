"""Fake mínimo del cliente Supabase (table/select/eq/in_/order/range/limit/
update/insert/delete, or_/ilike, joins embebidos y rpc match_miniatures)
para tests sin red. Lo que usan MB-2 y la búsqueda MB-1."""
import copy
import itertools
import math
import re


class _Resp:
  def __init__(self, data):
    self.data = data
    self.count = len(data) if isinstance(data, list) else None


class _Query:
  def __init__(self, sb, table):
    self.sb = sb
    self.table = table
    self.mode = "select"
    self.payload = None
    self.filters = []
    self.in_filters = []
    self.order_col = None
    self.order_desc = False
    self._range = None
    self._limit = None
    self.or_groups = []
    self.is_filters = []
    self._select = ""

  # -- construcción de query (supabase-py encadena en cualquier orden)
  def select(self, *a, **k):
    if a and isinstance(a[0], str):
      self._select = a[0]
    return self
  def eq(self, col, val):
    self.filters.append((col, val))
    return self
  def is_(self, col, val):
    self.is_filters.append((col, val))
    return self
  def or_(self, expr):
    self.or_groups.append(expr)
    return self
  def in_(self, col, vals):
    self.in_filters.append((col, list(vals)))
    return self
  def order(self, col, desc=False):
    self.order_col, self.order_desc = col, desc
    return self
  def range(self, a, b):
    self._range = (a, b)
    return self
  def limit(self, n):
    self._limit = n
    return self
  def update(self, payload):
    self.mode, self.payload = "update", payload
    return self
  def insert(self, payload):
    self.mode, self.payload = "insert", payload
    return self
  def delete(self):
    self.mode = "delete"
    return self
  def upsert(self, payload, on_conflict=None):
    self.mode, self.payload = "upsert", payload
    self._on_conflict = on_conflict
    return self

  def _ilike(self, value, pattern):
    if value is None:
      return False
    rx = ".*".join(re.escape(p) for p in str(pattern).split("%"))
    return re.fullmatch(rx, str(value), flags=re.IGNORECASE | re.DOTALL) is not None

  def _match_or(self, row, expr):
    for term in str(expr).split(","):
      parts = term.strip().split(".", 2)
      if len(parts) != 3:
        continue
      col, op, val = parts
      if op == "ilike" and self._ilike(row.get(col), val):
        return True
      if op == "eq" and str(row.get(col)) == val:
        return True
      if op == "is" and val == "null" and row.get(col) is None:
        return True
    return False

  def _match(self, row):
    for col, val in self.filters:
      if row.get(col) != val:
        return False
    for col, vals in self.in_filters:
      if row.get(col) not in vals:
        return False
    for col, val in self.is_filters:
      if str(val) == "null":
        if row.get(col) is not None:
          return False
      elif row.get(col) != val:
        return False
    for expr in self.or_groups:
      if not self._match_or(row, expr):
        return False
    return True

  def _attach_joins(self, row):
    """Emula joins embebidos de PostgREST: visual_metadata(*), lore(*),
    rpg_profile(...), gameplay_usage(...), images(...), miniature_tags(tags(name))."""
    for sub in ("visual_metadata", "lore", "rpg_profile", "gameplay_usage", "images"):
      if f"{sub}(" in self._select:
        row[sub] = [copy.deepcopy(r) for r in self.sb.tables.get(sub, [])
                    if r.get("miniature_id") == row.get("id")]
    if "miniature_tags(" in self._select:
      lst = []
      for r in self.sb.tables.get("miniature_tags", []):
        if r.get("miniature_id") != row.get("id"):
          continue
        nr = copy.deepcopy(r)
        tg = next((t for t in self.sb.tables.get("tags", []) if t.get("id") == r.get("tag_id")), None)
        nr["tags"] = {"name": tg["name"]} if tg and "tags(" in self._select else None
        lst.append(nr)
      row["miniature_tags"] = lst
    if "miniature_universes(" in self._select:
      lst = []
      for r in self.sb.tables.get("miniature_universes", []):
        if r.get("miniature_id") != row.get("id"):
          continue
        nr = copy.deepcopy(r)
        uni = next((u for u in self.sb.tables.get("universes", []) if u.get("id") == r.get("universe_id")), None)
        nr["universes"] = copy.deepcopy(uni) if uni else None
        lst.append(nr)
      row["miniature_universes"] = lst
    if "miniature_factions(" in self._select:
      lst = []
      for r in self.sb.tables.get("miniature_factions", []):
        if r.get("miniature_id") != row.get("id"):
          continue
        nr = copy.deepcopy(r)
        fac = next((f for f in self.sb.tables.get("factions", []) if f.get("id") == r.get("faction_id")), None)
        nr["factions"] = copy.deepcopy(fac) if fac else None
        lst.append(nr)
      row["miniature_factions"] = lst
    return row

  def execute(self):
    rows = self.sb.tables.setdefault(self.table, [])
    if self.mode == "insert":
      payload = self.payload if isinstance(self.payload, list) else [self.payload]
      inserted = []
      # PKs compuestas de los enlaces: reinsertar el mismo par = no-op
      # (PostgREST daria error de PK; los helpers de services/world chequean
      # antes, pero esto mantiene idempotentes bulk/inserts directos).
      _pk = {"miniature_tags": ("miniature_id", "tag_id"),
             "miniature_universes": ("miniature_id", "universe_id"),
             "miniature_factions": ("miniature_id", "faction_id")}
      for p in payload:
        if self.table in _pk:
          cols = _pk[self.table]
          ex = next((r for r in rows if all(r.get(c) == p.get(c) for c in cols)), None)
          if ex is not None:
            inserted.append(copy.deepcopy(ex))
            continue
        r = copy.deepcopy(p)
        r.setdefault("id", f"fake-{self.table}-{next(self.sb.counter)}")
        rows.append(r)
        inserted.append(copy.deepcopy(r))
      return _Resp(inserted)
    if self.mode == "upsert":
      payload = self.payload if isinstance(self.payload, list) else [self.payload]
      conflict = [c.strip() for c in str(getattr(self, "_on_conflict", "") or "").split(",") if c.strip()]
      out = []
      for p in payload:
        target = None
        if conflict:
          target = next((r for r in rows
                         if all(r.get(c) == p.get(c) for c in conflict)), None)
        elif p.get("id"):
          target = next((r for r in rows if r.get("id") == p.get("id")), None)
        if target is not None:
          target.update(copy.deepcopy(p))
          out.append(copy.deepcopy(target))
        else:
          r = copy.deepcopy(p)
          r.setdefault("id", f"fake-{self.table}-{next(self.sb.counter)}")
          rows.append(r)
          out.append(copy.deepcopy(r))
      return _Resp(out)
    matched = [r for r in rows if self._match(r)]
    if self.mode == "update":
      for r in matched:
        r.update(copy.deepcopy(self.payload))
      return _Resp([copy.deepcopy(r) for r in matched])
    if self.mode == "delete":
      self.sb.tables[self.table] = [r for r in rows if not self._match(r)]
      return _Resp([])
    if self.order_col:
      matched = sorted(matched, key=lambda r: str(r.get(self.order_col) or ""),
                       reverse=self.order_desc)
    if self._range is not None:
      a, b = self._range
      matched = matched[a:b + 1]
    if self._limit is not None:
      matched = matched[:self._limit]
    out = [copy.deepcopy(r) for r in matched]
    if self.table == "miniatures" and "(" in self._select:
      out = [self._attach_joins(r) for r in out]
    return _Resp(out)


class _RpcQuery:
  def __init__(self, sb, name, params):
    self.sb, self.name, self.params = sb, name, params or {}

  def execute(self):
    if self.name != "match_miniatures":
      return _Resp([])
    col = self.params.get("p_collection_id")
    emb = [float(x) for x in (self.params.get("p_embedding") or [])]
    limit = int(self.params.get("p_limit") or 100)
    norm = math.sqrt(sum(x * x for x in emb)) or 1.0
    rows = []
    for r in self.sb.tables.get("miniatures", []):
      vec = r.get("embedding")
      if r.get("collection_id") != col or not vec:
        continue
      vnorm = math.sqrt(sum(float(x) ** 2 for x in vec)) or 1.0
      sim = sum(float(a) * float(b) for a, b in zip(vec, emb)) / (vnorm * norm)
      rows.append({"miniature_id": r["id"], "similarity": sim})
    rows.sort(key=lambda r: -r["similarity"])
    return _Resp(rows[:limit])


class FakeSB:
  def __init__(self, tables=None):
    self.tables = {k: copy.deepcopy(v) for k, v in (tables or {}).items()}
    self.counter = itertools.count(1)

  def table(self, name):
    return _Query(self, name)

  def rpc(self, name, params=None):
    return _RpcQuery(self, name, params)
