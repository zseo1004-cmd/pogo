#!/usr/bin/env python3
"""
포켓몬 GO DB 자동 빌더 (v2)
- PokéAPI: 1~1025 한글 종명, 타입, 진화체인(preEvoMap) 자동 완성
- PvPoke(GitHub raw): 슈퍼/하이퍼/마스터 리그 랭킹·추천 기술(평타/해방기) 수집 -> PvP 티어 산출
- 레이드(PvE): 스탯·타입 기반 DPS 추정 점수 + 선택적 수동 보강(raid_overrides.json) 병합
- 기존 pokemon_db.json 호환 필드(tier, role, fast, charged, altCharged) 유지 + 상세 raid/pvp 필드 추가

실행:
  python3 build_pokemon_db.py
"""
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

DB_PATH = Path("pokemon_db.json")
OVERRIDES_PATH = Path("raid_overrides.json")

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

def fetch_json(url, retries=3, timeout=20):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "pogo-box-organizer-db/2.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:
            if i == retries - 1:
                return None
            time.sleep(0.6 * (i + 1))

def score_to_tier(score):
    if score >= 90:
        return "S"
    if score >= 78:
        return "A"
    if score >= 65:
        return "B"
    return "C"

def fetch_pokeapi_species(dex):
    species = fetch_json(f"https://pokeapi.co/api/v2/pokemon-species/{dex}/")
    pokemon = fetch_json(f"https://pokeapi.co/api/v2/pokemon/{dex}/")
    if not species or not pokemon:
        return dex, None

    ko_name = next(
        (n["name"] for n in species.get("names", []) if n["language"]["name"] == "ko"),
        pokemon["name"]
    )
    en_species = species.get("name", pokemon["name"])
    types = [
        TYPE_KO.get(t["type"]["name"], t["type"]["name"])
        for t in sorted(pokemon.get("types", []), key=lambda x: x["slot"])
    ]
    evo_from_en = None
    if species.get("evolves_from_species"):
        evo_from_en = species["evolves_from_species"]["name"]

    stats = {s["stat"]["name"]: s["base_stat"] for s in pokemon.get("stats", [])}
    atk = stats.get("attack", 50)
    sp_atk = stats.get("special-attack", 50)
    defense = stats.get("defense", 50)
    hp = stats.get("hp", 50)
    # 간단한 PvE 공격력 추정치 (외부 레이드 오버라이드 없을 때 fallback)
    pve_power = (max(atk, sp_atk) * 0.7 + min(atk, sp_atk) * 0.3) * 1.15 + (defense + hp) * 0.15

    return dex, {
        "ko_name": ko_name,
        "en_species": en_species,
        "types": types,
        "evo_from_en": evo_from_en,
        "pve_power": round(pve_power, 2),
    }

def load_pvpoke_rankings():
    pvp_by_species = {}
    for league, url in PVPOKE_URLS.items():
        data = fetch_json(url)
        if not isinstance(data, list):
            continue
        for entry in data:
            sid = entry.get("speciesId", "")
            if not sid:
                continue
            # shadow/알로라/가라르 접미사 제거한 기본 키도 함께 보조 매핑
            base_key = sid.split("_")[0]
            moveset = entry.get("moveset") or []
            score = float(entry.get("score", 0) or 0)
            info = {
                "league": league,
                "score": score,
                "moveset": moveset,
                "speciesId": sid,
            }
            for key in (sid, base_key):
                cur = pvp_by_species.get(key)
                if not cur or score > cur["score"]:
                    pvp_by_species[key] = info
    return pvp_by_species

def main():
    if not DB_PATH.exists():
        raise FileNotFoundError("pokemon_db.json이 같은 폴더에 있어야 합니다.")

    with DB_PATH.open("r", encoding="utf-8") as f:
        db = json.load(f)

    overrides = {}
    if OVERRIDES_PATH.exists():
        with OVERRIDES_PATH.open("r", encoding="utf-8") as f:
            overrides = json.load(f)

    # 1) PokéAPI 1~1025 수집
    poke_results = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_pokeapi_species, d) for d in range(1, 1026)]
        for fut in as_completed(futs):
            dex, info = fut.result()
            if info:
                poke_results[dex] = info

    # 영어 종명 -> 한국어 종명 매핑 (진화체인 자동 완성용)
    en_to_ko = {v["en_species"]: v["ko_name"] for v in poke_results.values()}
    pre_evo = dict(db.get("preEvoMap", {}))
    for info in poke_results.values():
        evo_from_en = info.get("evo_from_en")
        if evo_from_en and evo_from_en in en_to_ko:
            ko_child = info["ko_name"]
            ko_parent = en_to_ko[evo_from_en]
            if ko_child != ko_parent:
                pre_evo[ko_child] = ko_parent

    # 2) PvPoke 랭킹/추천 기술 수집
    pvp_map = load_pvpoke_rankings()

    # PvE 점수 정규화 기준
    max_pve = max((v["pve_power"] for v in poke_results.values()), default=1.0)

    # 3) tiers 병합
    for row in db.get("tiers", []):
        dex = row.get("dex")
        info = poke_results.get(dex)
        if info:
            row["name"] = info["ko_name"]
            row["types"] = info["types"]
            row.pop("note", None)

        name = row.get("name", "")
        en_key = (info or {}).get("en_species", "").lower()
        pvp = pvp_map.get(en_key) or pvp_map.get(en_key.replace("-", "_"))

        pvp_score = pvp["score"] if pvp else 0.0
        pvp_tier = score_to_tier(pvp_score) if pvp else "C"
        moveset = pvp["moveset"] if pvp else []
        pvp_fast = moveset[0] if len(moveset) > 0 else row.get("fast", "")
        pvp_charged = moveset[1] if len(moveset) > 1 else row.get("charged", "")
        pvp_alt = moveset[2] if len(moveset) > 2 else row.get("altCharged", "")

        pve_norm = ((info["pve_power"] / max_pve) * 100.0) if info and max_pve else 0.0
        raid_tier = score_to_tier(pve_norm)

        # 수동/외부 오버라이드(raid_overrides.json)가 있으면 우선 반영
        ov = overrides.get(str(dex)) or overrides.get(name) or {}
        raid_tier = ov.get("raidTier", raid_tier)
        raid_fast = ov.get("raidFast", row.get("fast", ""))
        raid_charged = ov.get("raidCharged", row.get("charged", ""))

        row["raid"] = {
            "tier": raid_tier,
            "fast": raid_fast,
            "charged": raid_charged,
        }
        row["pvp"] = {
            "tier": pvp_tier,
            "score": round(pvp_score, 1),
            "fast": pvp_fast,
            "charged": pvp_charged,
            "altCharged": pvp_alt,
        }

        # 기존 앱 호환 필드 유지
        if ov.get("role"):
            row["role"] = ov["role"]
        elif pvp and pvp_score >= 82 and pve_norm >= 82:
            row["role"] = "PvE+PvP"
        elif pvp and pvp_score >= 78:
            row["role"] = "PvP"
        else:
            row["role"] = "PvE"

        row["tier"] = raid_tier if row["role"] == "PvE" else (pvp_tier if row["role"] == "PvP" else max(raid_tier, pvp_tier, key=lambda t: {"S":4,"A":3,"B":2,"C":1}.get(t,0)))
        if raid_fast:
            row["fast"] = raid_fast
        if raid_charged:
            row["charged"] = raid_charged
        if pvp_alt:
            row["altCharged"] = pvp_alt

    db["version"] = "2026.12.24-pokeapi-pvpoke-v2"
    db["source"] = "pokeapi-v2+pvpoke-rankings"
    db["preEvoMap"] = pre_evo

    with DB_PATH.open("w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=2)

    print(f"완료: PokéAPI {len(poke_results)}/1025, 진화체인 {len(pre_evo)}개, PvPoke 매핑 {len(pvp_map)}개")

if __name__ == "__main__":
    main()
