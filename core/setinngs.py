# core/settings.py
from __future__ import annotations
import json
from typing import Any, Dict, List, Set, Optional
from core.db import db

def set_json(key: str, value: Any) -> None:
    with db() as conn:
        conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
        conn.commit()

def get_json(key: str, default: Any=None) -> Any:
    with db() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if not row: return default
    try: return json.loads(row["value"])
    except Exception: return default

K_ALLOWED_PARENTS="allowed_parent_ids"
K_PARENT_EVENT_MAP="parent_event_map"
K_TARGET_FAMILY="target_family_name"
K_HISTORY_CHANNEL="event_history_channel_id"
K_GEMINI_MODEL="gemini_model"
K_OCR_ENABLED="ocr_enabled"
K_EXTRA_EVENTS="extra_whitelist_events"

def get_allowed_parents(default: Optional[Set[int]]=None)->Set[int]:
    vals=get_json(K_ALLOWED_PARENTS, [])
    return set(int(v) for v in (vals or []))

def set_allowed_parents(parents: List[int])->None:
    set_json(K_ALLOWED_PARENTS, [int(p) for p in parents])

def get_parent_event_map(default: Optional[Dict[int,str]]=None)->Dict[int,str]:
    raw=get_json(K_PARENT_EVENT_MAP, {})
    return {int(k):str(v) for k,v in (raw or {}).items()}

def set_parent_event_map(m: Dict[int,str])->None:
    set_json(K_PARENT_EVENT_MAP, {str(int(k)):str(v) for k,v in m.items()})

def upsert_parent_event(pid:int, et:str)->None:
    m=get_parent_event_map(); m[int(pid)]=str(et); set_parent_event_map(m)

def remove_parent_event(pid:int)->None:
    m=get_parent_event_map(); m.pop(int(pid), None); set_parent_event_map(m)

def get_target_family_name(default: Optional[str]=None)->Optional[str]:
    return get_json(K_TARGET_FAMILY, default)

def set_target_family_name(name:str)->None:
    set_json(K_TARGET_FAMILY, str(name))

def get_event_history_channel_id(default: Optional[int]=None)->Optional[int]:
    v=get_json(K_HISTORY_CHANNEL, default)
    return int(v) if v not in (None,"") else default

def set_event_history_channel_id(cid:int)->None:
    set_json(K_HISTORY_CHANNEL, int(cid))

def get_gemini_model(default: Optional[str]=None)->Optional[str]:
    return get_json(K_GEMINI_MODEL, default)

def set_gemini_model(name:str)->None:
    set_json(K_GEMINI_MODEL, str(name))

def get_ocr_enabled(default: bool=True)->bool:
    v=get_json(K_OCR_ENABLED, default)
    return bool(v)

def set_ocr_enabled(val: bool)->None:
    set_json(K_OCR_ENABLED, bool(val))

def get_extra_events(default: Optional[List[str]]=None)->List[str]:
    vals=get_json(K_EXTRA_EVENTS, default or [])
    return [str(x).lower().strip() for x in (vals or [])]

def set_extra_events(events: List[str])->None:
    set_json(K_EXTRA_EVENTS, [str(e).lower().strip() for e in events])
