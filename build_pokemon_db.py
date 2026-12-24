#!/usr/bin/env python3
import json
import re
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path("pokemon_db.json")
OVERRIDES_PATH = Path("raid_overrides.json")
MOVE_CACHE_PATH = Path("move_ko_cache.json")
HEADERS = {"User-Agent": "Mozilla/5.0 (pogo-box-organizer-clean-v2)"}

TYPE_KO = {
    "normal": "노말", "fighting": "격투", "flying": "비행", "poison": "독",
    "ground": "땅", "rock": "바위", "bug": "벌레", "ghost": "고스트",
    "steel": "강철", "fire": "불꽃", "water": "물", "grass": "풀",
    "electric": "전기", "psychic": "에스퍼", "ice": "얼음", "dragon": "드래곤",
    "dark": "악", "fairy": "페어리",
}

REGION_SUFFIX_KO = {
    "alola": "알로라", "galar": "가라르", "hisui": "히스이", "paldea": "팔데아",
}

KNOWN_LEGACY_MOVES = {'AEROBLAST', 'AURA_WHEEL', 'BLAST_BURN', 'BODY_SLAM', 'COUNTER', 'DARK_PULSE', 'DISCHARGE', 'DOOM_DESIRE', 'DRACO_METEOR', 'DRAGON_ASCENT', 'DYNAMIC_PUNCH', 'EARTH_POWER', 'FREEZE_SHOCK', 'FRENZY_PLANT', 'FUSION_BOLT', 'FUSION_FLARE', 'HEX', 'HYDRO_CANNON', 'HYDRO_PUMP', 'ICE_BEAM', 'ICE_BURN', 'ICY_WIND', 'KARATE_CHOP', 'LEAF_BLADE', 'METEOR_MASH', 'MUD_SHOT', 'MYSTICAL_FIRE', 'OBLIVION_WING', 'ORIGIN_PULSE', 'OUTRAGE', 'PRECIPICE_BLADES', 'PSYSTRIKE', 'ROAR_OF_TIME', 'ROCK_SLIDE', 'ROCK_WRECKER', 'SACRED_SWORD', 'SEED_BOMB', 'SHADOW_BALL', 'SHADOW_BONE', 'SHADOW_CLAW', 'SHADOW_FORCE', 'SPACIAL_REND', 'THUNDERBOLT', 'THUNDER_SHOCK', 'WATERFALL', 'WATER_SHURIKEN'}


def fetch_json(url, retries=3, timeout=25):
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            if attempt == retries - 1:
                print(f"[WARN] fetch failed ({url}): {e}")
                return None
            time.sleep(0.8 * (attempt + 1))
    return None


def norm_key(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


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


def fetch_move_ko(move_id):
    slug = str(move_id or "").lower().replace("_", "-")
    data = fetch_json(f"https://pokeapi.co/api/v2/move/{slug}/", retries=2, timeout=15)
    if data:
        for n in data.get("names") or []:
            if (n.get("language") or {}).get("name") == "ko":
                return n.get("name")
    return None


def translate_moves_ko(move_ids, cache):
    unique = [mid for mid in move_ids if mid and norm_key(mid) not in cache]
    seen = set()
    to_fetch = []
    for mid in unique:
        k = norm_key(mid)
        if k not in seen:
            seen.add(k)
            to_fetch.append((k, mid))
    if to_fetch:
        def _work(pair):
            k, mid = pair
            ko = fetch_move_ko(mid)
            return k, (ko or str(mid).replace("_", " ").title())
        with ThreadPoolExecutor(max_workers=8) as ex:
            for k, val in ex.map(_work, to_fetch):
                cache[k] = val
    return {mid: cache.get(norm_key(mid), str(mid)) for mid in move_ids if mid}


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


def score_to_tier(score):
    if score >= 82: return "S"
    if score >= 62: return "A"
    if score >= 42: return "B"
    return "C"


def form_label_from_name(name):
    if "(가라르)" in name: return "가라르 리전폼"
    if "(알로라)" in name: return "알로라 리전폼"
    if "(히스이)" in name: return "히스이 리전폼"
    if "(팔데아)" in name: return "팔데아 리전폼"
    return "원종"


def infer_variety_ko_name(base_ko, slug, is_default):
    if is_default:
        return base_ko
    s = str(slug or "").lower()
    if any(k in s for k in ("-mega", "-gmax", "-totem", "-cap", "-busted")):
        return None
    for eng, ko_reg in REGION_SUFFIX_KO.items():
        if s.endswith(f"-{eng}") or f"-{eng}-" in s:
            return f"{base_ko}({ko_reg})"
    return None


def fetch_species_and_varieties(dex):
    sp = fetch_json(f"https://pokeapi.co/api/v2/pokemon-species/{dex}/")
    if not sp:
        return []
    base_ko = sp.get("name", str(dex))
    for n in sp.get("names") or []:
        if (n.get("language") or {}).get("name") == "ko":
            base_ko = n.get("name") or base_ko
            break
    en_species = sp.get("name", "")
    evo_from_en = (sp.get("evolves_from_species") or {}).get("name")
    region_ko = infer_region(dex)

    out = []
    for var in sp.get("varieties") or []:
        is_default = bool(var.get("is_default"))
        p_info = var.get("pokemon") or {}
        slug = p_info.get("name") or ""
        p_url = p_info.get("url")
        ko_name = infer_variety_ko_name(base_ko, slug, is_default)
        if not ko_name or not p_url:
            continue
        p_data = fetch_json(p_url)
        if not p_data:
            continue
        types_en = [t["type"]["name"] for t in sorted(p_data.get("types") or [], key=lambda x: x.get("slot", 1))]
        types_ko = [TYPE_KO.get(t, t) for t in types_en]
        stats = {s["stat"]["name"]: s.get("base_stat", 50) for s in (p_data.get("stats") or [])}
        atk = max(stats.get("attack", 50), stats.get("special-attack", 50))
        defense = (stats.get("defense", 50) + stats.get("special-defense", 50)) / 2.0
        hp = stats.get("hp", 50)
        pve_power = (atk ** 1.15) * (defense ** 0.35) * (hp ** 0.35)

        out.append({
            "dex": dex, "ko_name": ko_name, "en_species": en_species, "poke_slug": slug,
            "is_default": is_default, "evo_from_en": evo_from_en, "types_en": types_en,
            "types_ko": types_ko, "region_ko": region_ko, "pve_power": pve_power, "go_released": True,
        })
    return out


def is_legacy_move(move_id, moves_meta):
    s = str(move_id or "").upper()
    if s in KNOWN_LEGACY_MOVES:
        return True
    meta = moves_meta.get(move_id) or {}
    tags = [str(x).upper() for x in (meta.get("tags") or [])]
    return any("LEGACY" in t or "EXCLUSIVE" in t for t in tags)


def pick_moves(gm_entry, pvp_moveset, moves_meta, types_en, move_cache):
    type_set = set(t.lower() for t in (types_en or []))
    fast_list = (gm_entry or {}).get("fastMoves") or []
    charged_list = (gm_entry or {}).get("chargedMoves") or []

    def f_score(mid):
        m = moves_meta.get(mid) or {}
        stab = 1.25 if str(m.get("type", "")).lower() in type_set else 1.0
        return ((float(m.get("power", 0) or 0) * stab) + float(m.get("energyGain", 0) or 0) * 1.25) / max(1.0, float(m.get("turns", 1) or 1))

    def c_score(mid):
        m = moves_meta.get(mid) or {}
        stab = 1.25 if str(m.get("type", "")).lower() in type_set else 1.0
        return (float(m.get("power", 0) or 0) * stab) / max(35.0, float(m.get("energyCost", 50) or 50))

    fast_sorted = sorted(fast_list, key=f_score, reverse=True)
    charged_sorted = sorted(charged_list, key=c_score, reverse=True)

    fast_non_leg = [m for m in fast_sorted if not is_legacy_move(m, moves_meta)] or fast_sorted
    charged_non_leg = [m for m in charged_sorted if not is_legacy_move(m, moves_meta)] or charged_sorted

    p_fast = (pvp_moveset[0] if pvp_moveset and len(pvp_moveset) > 0 else "") or (fast_sorted[0] if fast_sorted else "")
    p_chg = (pvp_moveset[1] if pvp_moveset and len(pvp_moveset) > 1 else "") or (charged_sorted[0] if charged_sorted else "")
    p_alt = (pvp_moveset[2] if pvp_moveset and len(pvp_moveset) > 2 else "") or (charged_sorted[1] if len(charged_sorted) > 1 else "")

    fb_fast = p_fast if (p_fast and not is_legacy_move(p_fast, moves_meta)) else (fast_non_leg[0] if fast_non_leg else "")
    fb_chg = p_chg if (p_chg and not is_legacy_move(p_chg, moves_meta)) else (charged_non_leg[0] if charged_non_leg else "")

    ids = [x for x in (p_fast, p_chg, p_alt, fb_fast, fb_chg) if x]
    ko_map = translate_moves_ko(ids, move_cache) if ids else {}

    legacy_ids = [m for m in (p_fast, p_chg, p_alt) if m and is_legacy_move(m, moves_meta)]
    legacy_ko = [ko_map.get(m, m) for m in legacy_ids]

    def fmt(mid):
        if not mid:
            return "-"
        k = ko_map.get(mid, mid)
        return f"{k}*" if is_legacy_move(mid, moves_meta) else k

    return {
        "fast": fmt(p_fast),
        "charged": fmt(p_chg),
        "altCharged": fmt(p_alt),
        "fallbackFast": ko_map.get(fb_fast, "-") if fb_fast else "-",
        "fallbackCharged": ko_map.get(fb_chg, "-") if fb_chg else "-",
        "isLegacy": len(legacy_ids) > 0,
        "legacyMoves": legacy_ko,
    }


def load_gamemaster():
    urls = [
        "https://pvpoke.com/data/gamemaster.json",
        "https://raw.githubusercontent.com/pvpoke/pvpoke/master/src/data/gamemaster.json",
    ]
    poke_moves, moves_meta = {}, {}
    gm = None
    for u in urls:
        gm = fetch_json(u)
        if gm:
            print(f"[INFO] Loaded gamemaster from {u}")
            break
    if not gm:
        return poke_moves, moves_meta
    if isinstance(gm, dict):
        for m in gm.get("moves") or []:
            if m.get("moveId"):
                moves_meta[m["moveId"]] = m
        for p in gm.get("pokemon") or []:
            sid = p.get("speciesId")
            if sid:
                poke_moves[norm_key(sid)] = {
                    "fastMoves": p.get("fastMoves") or [],
                    "chargedMoves": p.get("chargedMoves") or [],
                }
    elif isinstance(gm, list):
        for entry in gm:
            if isinstance(entry, dict):
                mv = entry.get("move")
                if mv and mv.get("moveId"):
                    moves_meta[mv["moveId"]] = mv
                ps = entry.get("pokemon")
                if ps and ps.get("speciesId"):
                    poke_moves[norm_key(ps["speciesId"])] = {
                        "fastMoves": ps.get("fastMoves") or [],
                        "chargedMoves": ps.get("chargedMoves") or [],
                    }
    return poke_moves, moves_meta


def load_pvp_rankings():
    pvp_map = {}
    targets = [
        ("great", "https://pvpoke.com/data/rankings/all/overall/rankings-1500.json"),
        ("ultra", "https://pvpoke.com/data/rankings/all/overall/rankings-2500.json"),
        ("master", "https://pvpoke.com/data/rankings/all/overall/rankings-10000.json"),
    ]
    for tag, url in targets:
        data = fetch_json(url)
        if isinstance(data, list):
            print(f"[INFO] Loaded PvP {tag}: {len(data)} entries")
            for idx, item in enumerate(data):
                sid = item.get("speciesId")
                if not sid:
                    continue
                pvp_map.setdefault(norm_key(sid), {})[tag] = {
                    "score": max(1.0, 100.0 - idx * 0.25),
                    "moveset": item.get("moveset") or [],
                }
    return pvp_map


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
        futs = [ex.submit(fetch_species_and_varieties, dex) for dex in range(1, 1026)]
        for fut in as_completed(futs):
            poke_entries.extend(fut.result() or [])

    poke_entries.sort(key=lambda r: (r["dex"], 0 if r["is_default"] else 1, r["ko_name"]))
    en_default_ko, en_region_ko = {}, {}
    for r in poke_entries:
        if r["is_default"]:
            en_default_ko[r["en_species"]] = r["ko_name"]
        for eng, ko_reg in REGION_SUFFIX_KO.items():
            if f"-{eng}" in r["poke_slug"]:
                en_region_ko[(r["en_species"], ko_reg)] = r["ko_name"]

    pre_evo = {}
    for r in poke_entries:
        evo_from = r.get("evo_from_en")
        if not evo_from:
            continue
        reg_match = next((ko_reg for eng, ko_reg in REGION_SUFFIX_KO.items() if f"-{eng}" in r["poke_slug"]), None)
        parent = (en_region_ko.get((evo_from, reg_match)) if reg_match else None) or en_default_ko.get(evo_from)
        child = r["ko_name"]
        if parent and child != parent:
            cur = pre_evo.get(parent)
            if not cur:
                pre_evo[parent] = child
            elif isinstance(cur, list):
                if child not in cur:
                    cur.append(child)
            elif cur != child:
                pre_evo[parent] = [cur, child]

    gm_poke_moves, gm_moves_meta = load_gamemaster()
    pvp_map = load_pvp_rankings()

    max_pve = max((v["pve_power"] for v in poke_entries), default=1.0)
    tiers = []
    seen = set()

    for info in poke_entries:
        ko_name = info["ko_name"]
        if ko_name in seen:
            continue
        seen.add(ko_name)

        dex = info["dex"]
        slug_k = norm_key(info["poke_slug"])
        en_k = norm_key(info["en_species"])
        pvp_entry = pvp_map.get(slug_k) or pvp_map.get(en_k) or {}
        gm_entry = gm_poke_moves.get(slug_k) or gm_poke_moves.get(en_k)

        pvp_score = max((v.get("score", 0) for v in pvp_entry.values()), default=0.0)
        pve_score = (info["pve_power"] / max_pve) * 100.0
        pvp_tier = score_to_tier(pvp_score) if pvp_score > 0 else "C"
        raid_tier = score_to_tier(pve_score)

        moveset = []
        for lg in ("master", "ultra", "great"):
            if lg in pvp_entry and pvp_entry[lg].get("moveset"):
                moveset = pvp_entry[lg]["moveset"]
                break

        mv = pick_moves(gm_entry, moveset, gm_moves_meta, info["types_en"], move_cache)

        ov = overrides.get(ko_name) or overrides.get(str(dex)) or {}
        fast = ov.get("fast") or mv["fast"]
        charged = ov.get("charged") or mv["charged"]
        alt_charged = ov.get("altCharged") or mv["altCharged"]
        if ov.get("raidTier"):
            raid_tier = ov["raidTier"]

        tier = raid_tier if pve_score >= pvp_score else pvp_tier
        role = "레이드/PvP" if (raid_tier in ("S", "A") and pvp_tier in ("S", "A")) else (
            "레이드" if pve_score >= pvp_score else ("PvP" if pvp_score > 0 else "도감용")
        )
        keep_count = 6 if tier == "S" else (3 if tier == "A" else (2 if tier == "B" else 1))

        evo_before = []
        for p, c in pre_evo.items():
            children = c if isinstance(c, list) else [c]
            if ko_name in children:
                evo_before.append(p)
        evo_after = pre_evo.get(ko_name, [])
        if isinstance(evo_after, str):
            evo_after = [evo_after]

        tiers.append({
            "dex": dex, "name": ko_name, "formLabel": form_label_from_name(ko_name),
            "region": info["region_ko"], "tier": tier, "role": role, "keepCount": keep_count,
            "stardust": 0, "fast": fast or "-", "charged": charged or "-", "altCharged": alt_charged or "-",
            "fallbackFast": mv["fallbackFast"], "fallbackCharged": mv["fallbackCharged"],
            "isLegacy": mv["isLegacy"], "legacyMoves": mv["legacyMoves"],
            "types": info["types_ko"], "goReleased": True, "raidTier": raid_tier, "pvpTier": pvp_tier,
            "pveScore": round(pve_score, 1), "pvpScore": round(pvp_score, 1),
            "evoBefore": evo_before, "evoAfter": evo_after,
        })

    out = {
        "version": "clean-v2-full",
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(tiers), "preEvoMap": pre_evo, "tiers": tiers,
    }
    DB_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    save_move_cache(move_cache)
    print(f"[DONE] Saved Clean-v2: {len(tiers)} entries | GM pokemon={len(gm_poke_moves)} moves={len(gm_moves_meta)} pvp_keys={len(pvp_map)}")


if __name__ == "__main__":
    main()
