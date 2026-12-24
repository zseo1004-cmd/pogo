#!/usr/bin/env python3
"""
포켓몬 GO DB 자동 빌더 (v4 - 전 종 무브셋/한글명/레이드·PvP 자동 보강)
- PokéAPI: 1~1025 한글 종명, 타입, 진화체인(preEvoMap) 수집
- PvPoke gamemaster.json: 전체 포켓몬의 fastMoves/chargedMoves 및 기술 메타데이터 수집
- PvPoke rankings-1500/2500/10000.json: 실전 리그 랭킹 및 추천 기술 반영
- PokéAPI move 한글명 자동 캐시(move_ko_cache.json)로 영문 기술 ID를 한국어 기술명으로 변환
- 랭킹에 없는 포켓몬(멍파치, 대도각참 등)도 타입 일치(STAB)·위력/에너지 효율 기반 자동 추천 기술 및 PvE/PvP 티어 산출
- raid_overrides.json 수동 보강 병합
"""
import json
from datetime import datetime, timezone
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

DB_PATH = Path("pokemon_db.json")
OVERRIDES_PATH = Path("raid_overrides.json")
MOVE_CACHE_PATH = Path("move_ko_cache.json")

TYPE_KO = {
    "normal": "노말", "fighting": "격투", "flying": "비행", "poison": "독",
    "ground": "땅", "rock": "바위", "bug": "벌레", "ghost": "고스트",
    "steel": "강철", "fire": "불꽃", "water": "물", "grass": "풀",
    "electric": "전기", "psychic": "에스퍼", "ice": "얼음", "dragon": "드래곤",
    "dark": "악", "fairy": "페어리"
}

PVPOKE_URLS = {
    "great": "https://raw.githubusercontent.com/pvpoke/pvpoke/master/src/data/rankings/all/overall/rankings-1500.json",
    "ultra": "https://raw.githubusercontent.com/pvpoke/pvpoke/master/src/data/rankings/all/overall/rankings-2500.json",
    "master": "https://raw.githubusercontent.com/pvpoke/pvpoke/master/src/data/rankings/all/overall/rankings-10000.json",
}
PVPOKE_GAMEMASTER_URL = "https://raw.githubusercontent.com/pvpoke/pvpoke/master/src/data/gamemaster.json"

def fetch_json(url, retries=3, timeout=25):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pogo-box-organizer-db/4.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if i == retries - 1:
                return None
            time.sleep(0.6 * (i + 1))

def normalize_move_key(move_id):
    return re.sub(r"[^a-z0-9]", "", str(move_id or "").lower())

def load_move_cache():
    if MOVE_CACHE_PATH.exists():
        try:
            return json.loads(MOVE_CACHE_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}

def save_move_cache(cache):
    try:
        MOVE_CACHE_PATH.write_text(json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    except Exception:
        pass

def fetch_pokeapi_move_ko(slug):
    data = fetch_json(f"https://pokeapi.co/api/v2/move/{slug}", retries=2, timeout=15)
    if not data:
        return None
    for name_obj in data.get("names", []):
        if name_obj.get("language", {}).get("name") == "ko":
            return name_obj.get("name")
    return None

def translate_moves_ko(move_ids, cache):
    missing = []
    for mid in move_ids:
        key = normalize_move_key(mid)
        if key and key not in cache:
            missing.append((key, mid))
    if missing:
        def work(pair):
            key, mid = pair
            slug = re.sub(r"_blast_burn|_hydro_cannon|_frenzy_plant|_ meteor_mash|_aura_wheel.*|_shadow.*|_fast$", "", str(mid).lower()).replace("_", "-")
            ko = fetch_pokeapi_move_ko(slug)
            if not ko:
                ko = fetch_pokeapi_move_ko(str(mid).lower().replace("_", "-"))
            return key, ko or str(mid).replace("_", " ").title()
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = [ex.submit(work, pair) for pair in missing[:300]]
            for fut in as_completed(futs):
                k, ko_name = fut.result()
                cache[k] = ko_name
        save_move_cache(cache)
    return [cache.get(normalize_move_key(m), str(m)) for m in move_ids]

def score_to_tier(score):
    if score >= 90:
        return "S"
    if score >= 78:
        return "A"
    if score >= 62:
        return "B"
    return "C"

def infer_region(dex):
    if dex <= 151: return "관동"
    if dex <= 251: return "성도"
    if dex <= 386: return "호연"
    if dex <= 493: return "신오"
    if dex <= 649: return "하나"
    if dex <= 721: return "칼로스"
    if dex <= 809: return "알로라"
    if dex <= 905: return "가라르/히스이"
    return "팔데아"

def fetch_species_info(dex):
    sp = fetch_json(f"https://pokeapi.co/api/v2/pokemon-species/{dex}")
    if not sp:
        return None
    ko_name = f"Dex#{dex:04d}"
    for n in sp.get("names", []):
        if n.get("language", {}).get("name") == "ko":
            ko_name = n.get("name")
            break
    evo_from = sp.get("evolves_from_species")
    evo_from_en = evo_from.get("name") if evo_from else None

    pk = fetch_json(f"https://pokeapi.co/api/v2/pokemon/{dex}")
    types_ko = []
    types_en = []
    atk = def_ = hp = 100
    if pk:
        for t in sorted(pk.get("types", []), key=lambda x: x.get("slot", 99)):
            t_en = t.get("type", {}).get("name", "")
            types_en.append(t_en)
            if t_en in TYPE_KO:
                types_ko.append(TYPE_KO[t_en])
        stats = {s["stat"]["name"]: s["base_stat"] for s in pk.get("stats", [])}
        atk = stats.get("attack", 100)
        def_ = stats.get("defense", 100)
        hp = stats.get("hp", 100)

    pve_power = (atk * 1.4 + hp * 0.4 + def_ * 0.2)
    return {
        "dex": dex,
        "ko_name": ko_name,
        "en_species": sp.get("name", ""),
        "types_ko": types_ko,
        "types_en": types_en,
        "pve_power": pve_power,
        "evo_from_en": evo_from_en,
        "go_released": dex <= 990,
    }

def load_pvpoke_rankings():
    result = {}
    for league, url in PVPOKE_URLS.items():
        data = fetch_json(url)
        if not isinstance(data, list):
            continue
        for idx, row in enumerate(data):
            sid = str(row.get("speciesId", "")).lower()
            if not sid:
                continue
            base_id = sid.split("_")[0]
            entry = {
                "rank": idx + 1,
                "score": float(row.get("score", 0) or 0),
                "moveset": row.get("moveset") or [],
            }
            for key in (sid, base_id):
                prev = result.get(key, {})
                prev_league = prev.get(league)
                if not prev_league or entry["score"] > prev_league["score"]:
                    prev[league] = entry
                    result[key] = prev
    return result

def build_gamemaster_maps():
    gm = fetch_json(PVPOKE_GAMEMASTER_URL)
    if not isinstance(gm, dict):
        return {}, {}
    moves_meta = {}
    for m in gm.get("moves", []):
        mid = m.get("moveId")
        if mid:
            moves_meta[mid] = m
    poke_moves = {}
    for p in gm.get("pokemon", []):
        sid = str(p.get("speciesId", "")).lower()
        if not sid:
            continue
        base_id = sid.split("_")[0]
        entry = {
            "fastMoves": p.get("fastMoves") or [],
            "chargedMoves": p.get("chargedMoves") or [],
            "types": [str(t).lower() for t in (p.get("types") or [])],
        }
        if sid not in poke_moves:
            poke_moves[sid] = entry
        if base_id not in poke_moves:
            poke_moves[base_id] = entry
    return poke_moves, moves_meta

def pick_best_moves_from_gamemaster(gm_entry, moves_meta, types_en, move_cache):
    if not gm_entry:
        return "", "", "", False
    type_set = set(t.lower() for t in (types_en or []))
    fast_list = gm_entry.get("fastMoves") or []
    charged_list = gm_entry.get("chargedMoves") or []

    def fast_score(mid):
        meta = moves_meta.get(mid, {})
        mtype = str(meta.get("type", "")).lower()
        power = float(meta.get("power", 0) or 0)
        energy = float(meta.get("energyGain", 0) or 0)
        turns = max(1.0, float(meta.get("turns", 1) or 1))
        stab = 1.2 if mtype in type_set else 1.0
        return ((power * stab) + energy * 1.2) / turns

    def charged_score(mid):
        meta = moves_meta.get(mid, {})
        mtype = str(meta.get("type", "")).lower()
        power = float(meta.get("power", 0) or 0)
        energy = max(35.0, float(meta.get("energyCost", 50) or 50))
        stab = 1.2 if mtype in type_set else 1.0
        return (power * stab) / energy

    fast_sorted = sorted(fast_list, key=fast_score, reverse=True)
    charged_sorted = sorted(charged_list, key=charged_score, reverse=True)

    selected = [x for x in (fast_sorted[:1] + charged_sorted[:2]) if x]
    ko_names = translate_moves_ko(selected, move_cache)
    fast_ko = ko_names[0] if len(ko_names) > 0 else ""
    charged_ko = ko_names[1] if len(ko_names) > 1 else ""
    alt_ko = ko_names[2] if len(ko_names) > 2 else ""
    is_legacy = any("LEGACY" in str(m).upper() for m in selected)
    return fast_ko, charged_ko, alt_ko, is_legacy


REGION_SUFFIX_KO = {
    "alola": "알로라",
    "galar": "가라르",
    "hisui": "히스이",
    "paldea": "팔데아",
}

def infer_variety_ko_name(base_ko_name, variety_slug, is_default):
    slug = str(variety_slug or "").lower()
    if is_default:
        return base_ko_name
    for key, ko_region in REGION_SUFFIX_KO.items():
        if f"-{key}" in slug:
            return f"{base_ko_name}({ko_region})"
    # Skip mega/gmax/totem noise unless regional
    return None

def fetch_species_and_varieties(dex):
    sp = fetch_json(f"https://pokeapi.co/api/v2/pokemon-species/{dex}")
    if not sp:
        return []
    ko_name = f"Dex#{dex:04d}"
    for n in sp.get("names", []):
        if n.get("language", {}).get("name") == "ko":
            ko_name = n.get("name")
            break
    evo_from = sp.get("evolves_from_species")
    evo_from_en = evo_from.get("name") if evo_from else None

    varieties = sp.get("varieties") or []
    results = []
    for v in varieties:
        is_default = bool(v.get("is_default"))
        poke_obj = v.get("pokemon") or {}
        poke_name = str(poke_obj.get("name") or "").lower()
        poke_url = poke_obj.get("url") or ""
        var_ko = infer_variety_ko_name(ko_name, poke_name, is_default)
        if not var_ko:
            continue

        pk = fetch_json(poke_url) if poke_url else fetch_json(f"https://pokeapi.co/api/v2/pokemon/{poke_name}")
        types_ko = []
        types_en = []
        atk = def_ = hp = 100
        if pk:
            for t in sorted(pk.get("types", []), key=lambda x: x.get("slot", 99)):
                t_en = t.get("type", {}).get("name", "")
                types_en.append(t_en)
                if t_en in TYPE_KO:
                    types_ko.append(TYPE_KO[t_en])
            stats = {s["stat"]["name"]: s["base_stat"] for s in pk.get("stats", [])}
            atk = stats.get("attack", 100)
            def_ = stats.get("defense", 100)
            hp = stats.get("hp", 100)

        # Regional form region override
        region_ko = infer_region(dex)
        for key, ko_reg in REGION_SUFFIX_KO.items():
            if f"-{key}" in poke_name:
                region_ko = ko_reg
                break

        pve_power = (atk * 1.4 + hp * 0.4 + def_ * 0.2)
        results.append({
            "dex": dex,
            "is_default": is_default,
            "ko_name": var_ko,
            "base_ko_name": ko_name,
            "en_species": sp.get("name", ""),
            "poke_slug": poke_name,
            "region_ko": region_ko,
            "types_ko": types_ko,
            "types_en": types_en,
            "pve_power": pve_power,
            "evo_from_en": evo_from_en,
            "go_released": dex <= 990,
        })
    return results


def is_legacy_move_id(move_id, moves_meta):
    s = str(move_id or "").upper()
    if any(k in s for k in ("LEGACY", "EXCLUSIVE", "EVENT", "COMMUNITY", "BLAST_BURN", "HYDRO_CANNON", "FRENZY_PLANT", "METEOR_MASH", "AURA_WHEEL", "SHADOW_FORCE", "ROAR_OF_TIME", "SPACIAL_REND")):
        return True
    meta = moves_meta.get(move_id) or {}
    tags = [str(x).upper() for x in (meta.get("tags") or [])]
    return any("LEGACY" in t or "EXCLUSIVE" in t for t in tags)

def pick_moves_with_fallback(gm_entry, pvp_moveset, moves_meta, types_en, move_cache):
    type_set = set(t.lower() for t in (types_en or []))
    fast_list = (gm_entry or {}).get("fastMoves") or []
    charged_list = (gm_entry or {}).get("chargedMoves") or []

    def fast_score(mid):
        meta = moves_meta.get(mid, {})
        mtype = str(meta.get("type", "")).lower()
        power = float(meta.get("power", 0) or 0)
        energy = float(meta.get("energyGain", 0) or 0)
        turns = max(1.0, float(meta.get("turns", 1) or 1))
        stab = 1.25 if mtype in type_set else 1.0
        return ((power * stab) + energy * 1.25) / turns

    def charged_score(mid):
        meta = moves_meta.get(mid, {})
        mtype = str(meta.get("type", "")).lower()
        power = float(meta.get("power", 0) or 0)
        energy = max(35.0, float(meta.get("energyCost", 50) or 50))
        stab = 1.25 if mtype in type_set else 1.0
        return (power * stab) / energy

    fast_sorted = sorted(fast_list, key=fast_score, reverse=True)
    charged_sorted = sorted(charged_list, key=charged_score, reverse=True)

    # Non-legacy pools for fallback (차선책)
    fast_non_leg = [m for m in fast_sorted if not is_legacy_move_id(m, moves_meta)] or fast_sorted
    charged_non_leg = [m for m in charged_sorted if not is_legacy_move_id(m, moves_meta)] or charged_sorted

    # Primary moveset: PvPoke moveset if available, else gm best
    primary_fast = ""
    primary_charged = ""
    primary_alt = ""
    if pvp_moveset:
        primary_fast = pvp_moveset[0] if len(pvp_moveset) > 0 else ""
        primary_charged = pvp_moveset[1] if len(pvp_moveset) > 1 else ""
        primary_alt = pvp_moveset[2] if len(pvp_moveset) > 2 else ""

    if not primary_fast and fast_sorted:
        primary_fast = fast_sorted[0]
    if not primary_charged and charged_sorted:
        primary_charged = charged_sorted[0]
    if not primary_alt and len(charged_sorted) > 1:
        primary_alt = charged_sorted[1]

    # Fallback (차선책: 레거시 제외 추천)
    fb_fast = primary_fast if (primary_fast and not is_legacy_move_id(primary_fast, moves_meta)) else (fast_non_leg[0] if fast_non_leg else "")
    fb_charged = primary_charged if (primary_charged and not is_legacy_move_id(primary_charged, moves_meta)) else (charged_non_leg[0] if charged_non_leg else "")
    fb_alt = ""
    for m in charged_non_leg:
        if m != fb_charged:
            fb_alt = m
            break
    if not fb_alt and len(charged_non_leg) > 0:
        fb_alt = charged_non_leg[0]

    raw_ids = [x for x in (primary_fast, primary_charged, primary_alt, fb_fast, fb_charged, fb_alt) if x]
    ko_map = {}
    if raw_ids:
        ko_vals = translate_moves_ko(raw_ids, move_cache)
        for rid, kval in zip(raw_ids, ko_vals):
            ko_map[rid] = kval

    legacy_ids = [m for m in (primary_fast, primary_charged, primary_alt) if m and is_legacy_move_id(m, moves_meta)]
    legacy_ko = [ko_map.get(m, m) for m in legacy_ids]

    def fmt_move(mid):
        if not mid:
            return "-"
        k = ko_map.get(mid, mid)
        return (k + "*") if is_legacy_move_id(mid, moves_meta) else k

    return {
        "fast": fmt_move(primary_fast),
        "charged": fmt_move(primary_charged),
        "altCharged": fmt_move(primary_alt),
        "fallbackFast": ko_map.get(fb_fast, "-") if fb_fast else "-",
        "fallbackCharged": ko_map.get(fb_charged, "-") if fb_charged else "-",
        "fallbackAltCharged": ko_map.get(fb_alt, "-") if fb_alt else "-",
        "isLegacy": len(legacy_ids) > 0,
        "legacyMoves": legacy_ko,
    }

def main():
    overrides = {}
    if OVERRIDES_PATH.exists():
        try:
            overrides = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
        except Exception:
            overrides = {}

    move_cache = load_move_cache()
    poke_entries = []
    with ThreadPoolExecutor(max_workers=12) as ex:
        futs = {ex.submit(fetch_species_and_varieties, dex): dex for dex in range(1, 1026)}
        for fut in as_completed(futs):
            rows = fut.result() or []
            poke_entries.extend(rows)

    poke_entries.sort(key=lambda r: (r["dex"], 0 if r["is_default"] else 1, r["ko_name"]))

    en_default_ko = {}
    en_region_ko = {}
    for r in poke_entries:
        if r["is_default"]:
            en_default_ko[r["en_species"]] = r["ko_name"]
        for key, ko_reg in REGION_SUFFIX_KO.items():
            if f"-{key}" in r["poke_slug"]:
                en_region_ko[(r["en_species"], ko_reg)] = r["ko_name"]

    pre_evo = {}
    for r in poke_entries:
        evo_from_en = r.get("evo_from_en")
        if not evo_from_en:
            continue
        ko_child = r["ko_name"]
        reg_match = next((ko_reg for key, ko_reg in REGION_SUFFIX_KO.items() if f"-{key}" in r["poke_slug"]), None)
        ko_parent = en_region_ko.get((evo_from_en, reg_match)) if reg_match else None
        if not ko_parent:
            ko_parent = en_default_ko.get(evo_from_en)
        if ko_parent and ko_child != ko_parent:
            existing = pre_evo.get(ko_parent)
            if not existing:
                pre_evo[ko_parent] = ko_child
            elif isinstance(existing, list):
                if ko_child not in existing:
                    existing.append(ko_child)
            elif existing != ko_child:
                pre_evo[ko_parent] = [existing, ko_child]

    pvp_map = {}
    gm_poke_moves = {}
    gm_moves_meta = {}
    try:
        gm = (
            fetch_json("https://pvpoke.com/data/gamemaster.json")
            or fetch_json("https://raw.githubusercontent.com/pvpoke/pvpoke/master/src/data/gamemaster.json")
            or fetch_json("https://raw.githubusercontent.com/pvpoke/gamemaster/master/gamemaster.json")
        )
        if isinstance(gm, dict):
            pokemon_list = gm.get("pokemon") or []
            moves_list = gm.get("moves") or []
            for m in moves_list:
                mid = m.get("moveId")
                if mid:
                    gm_moves_meta[mid] = m
            for p in pokemon_list:
                sid = str(p.get("speciesId") or "").lower()
                if not sid:
                    continue
                key = re.sub(r"[^a-z0-9]", "", sid)
                gm_poke_moves[key] = {
                    "fastMoves": p.get("fastMoves") or [],
                    "chargedMoves": p.get("chargedMoves") or [],
                }
        elif isinstance(gm, list):
            for entry in gm:
                ps = entry.get("pokemon")
                if ps and ps.get("speciesId"):
                    sid = str(ps["speciesId"]).lower()
                    key = re.sub(r"[^a-z0-9]", "", sid)
                    gm_poke_moves[key] = {
                        "fastMoves": ps.get("fastMoves") or [],
                        "chargedMoves": ps.get("chargedMoves") or [],
                    }
                mv = entry.get("move")
                if mv and mv.get("moveId"):
                    gm_moves_meta[mv["moveId"]] = mv
    except Exception:
        pass

    for league, tag in (("all", "great"), ("all", "ultra"), ("all", "master")):
        try:
            url = f"https://pvpoke.com/data/rankings/{league}/overall/rankings-1500.json" if tag == "great" else (
                f"https://pvpoke.com/data/rankings/{league}/overall/rankings-2500.json" if tag == "ultra" else
                f"https://pvpoke.com/data/rankings/{league}/overall/rankings-10000.json"
            )
            data = fetch_json(url)
            if isinstance(data, list):
                for rank_idx, item in enumerate(data):
                    sid = str(item.get("speciesId") or "").lower()
                    if not sid:
                        continue
                    key = re.sub(r"[^a-z0-9]", "", sid)
                    score = max(1.0, 100.0 - rank_idx * 0.25)
                    pvp_map.setdefault(key, {})[tag] = {
                        "score": score,
                        "moveset": item.get("moveset") or [],
                    }
        except Exception:
            pass

    max_pve = max((v["pve_power"] for v in poke_entries), default=1.0)
    tiers = []
    seen_names = set()
    for info in poke_entries:
        dex = info["dex"]
        ko_name = info["ko_name"]
        if ko_name in seen_names:
            continue
        seen_names.add(ko_name)

        poke_slug = info.get("poke_slug", "")
        slug_key = re.sub(r"[^a-z0-9]", "", poke_slug.lower())
        en_key = re.sub(r"[^a-z0-9]", "", info["en_species"].lower())
        pvp_entry = pvp_map.get(slug_key) or pvp_map.get(en_key) or pvp_map.get(en_key.split("-")[0]) or {}
        gm_entry = gm_poke_moves.get(slug_key) or gm_poke_moves.get(en_key) or gm_poke_moves.get(en_key.split("-")[0])

        best_pvp_score = max((v.get("score", 0) for v in pvp_entry.values()), default=0.0)
        pve_score = (info["pve_power"] / max_pve) * 100.0
        pvp_tier = score_to_tier(best_pvp_score) if best_pvp_score > 0 else "C"
        raid_tier = score_to_tier(pve_score)

        moveset = []
        for lg in ("master", "ultra", "great"):
            if lg in pvp_entry and pvp_entry[lg].get("moveset"):
                moveset = pvp_entry[lg]["moveset"]
                break

        mv = pick_moves_with_fallback(gm_entry, moveset, gm_moves_meta, info.get("types_en"), move_cache)
        fast = mv["fast"]
        charged = mv["charged"]
        alt_charged = mv["altCharged"]
        fallback_fast = mv["fallbackFast"]
        fallback_charged = mv["fallbackCharged"]
        fallback_alt = mv["fallbackAltCharged"]
        is_legacy = mv["isLegacy"]
        legacy_moves = mv["legacyMoves"]

        ov = overrides.get(ko_name) or overrides.get(str(dex)) or {}
        if ov.get("raidTier"):
            raid_tier = ov["raidTier"]
        if ov.get("fast"):
            fast = ov["fast"]
        if ov.get("charged"):
            charged = ov["charged"]
        if ov.get("altCharged"):
            alt_charged = ov["altCharged"]

        tier = raid_tier if pve_score >= best_pvp_score else pvp_tier
        role = "레이드/PvP" if (raid_tier in ("S", "A") and pvp_tier in ("S", "A")) else (
            "레이드" if pve_score >= best_pvp_score else ("PvP" if best_pvp_score > 0 else "도감용")
        )
        keep_count = 6 if tier == "S" else (3 if tier == "A" else (2 if tier == "B" else 1))

        tiers.append({
            "dex": dex,
            "name": ko_name,
            "formLabel": "가라르 리전폼" if "(가라르)" in ko_name else ("알로라 리전폼" if "(알로라)" in ko_name else ("히스이 리전폼" if "(히스이)" in ko_name else ("팔데아 리전폼" if "(팔데아)" in ko_name else "일반/원종"))),
            "region": info.get("region_ko") or infer_region(dex),
            "tier": tier,
            "role": role,
            "keepCount": keep_count,
            "stardust": 0,
            "fast": fast or "-",
            "charged": charged or "-",
            "altCharged": alt_charged or "-",
            "fallbackFast": fallback_fast,
            "fallbackCharged": fallback_charged,
            "fallbackAltCharged": fallback_alt,
            "isLegacy": is_legacy,
            "legacyMoves": legacy_moves,
            "types": info["types_ko"],
            "goReleased": info["go_released"],
            "raidTier": raid_tier,
            "pvpTier": pvp_tier,
            "pveScore": round(pve_score, 1),
            "pvpScore": round(best_pvp_score, 1),
            "note": ("레거시 기술 포함 · 차선책: " + fallback_fast + " / " + fallback_charged) if is_legacy else "gamemaster+PvPoke+PokéAPI 자동 산출"
        })

    updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = {
        "version": "2026.12.24-legacy-types-v8",
        "updatedAt": updated_at,
        "count": len(tiers),
        "preEvoMap": pre_evo,
        "tiers": tiers,
    }
    DB_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    save_move_cache(move_cache)
    print(f"GM pokemon={len(gm_poke_moves)} moves={len(gm_moves_meta)} pvp_keys={len(pvp_map)} | Updated {DB_PATH}: {len(tiers)} entries")

if __name__ == "__main__":
    main()
