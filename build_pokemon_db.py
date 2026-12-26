#!/usr/bin/env python3
"""
포켓몬 GO 박스 정리기 DB 자동 빌더 (clean-v3)
- PokéAPI: 1~1025 한글 종명, 리전폼(알로라/가라르/히스이/팔데아), 속성(타입)
- PokéAPI evolution-chain: 전체 진화 전(evoBefore) / 진화 후(evoAfter) / 리전폼 분리 매핑
- PvPoke gamemaster.json: fastMoves / chargedMoves / eliteMoves / legacyMoves 수집
- 내장 핵심 레거시 기술(커뮤니티 데이·전설·레이드시그니처 등) 보강: 한카리아스(대지의힘) 등 누락 방지
- 포획 추천 등급(catchLabel): 필수 / 추천 / 상황별 / 패스
"""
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
HEADERS = {"User-Agent": "Mozilla/5.0 (pogo-box-organizer-clean-v3)"}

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

# PokéAPI / PvPoke 태그 누락 대비 주요 레거시·커뮤데이·전용 기술
KNOWN_LEGACY_MOVES = {
    "BLAST_BURN", "HYDRO_CANNON", "FRENZY_PLANT", "METEOR_MASH", "AURA_WHEEL",
    "SHADOW_FORCE", "ROAR_OF_TIME", "SPACIAL_REND", "PSYSTRIKE", "SACRED_SWORD",
    "AEROBLAST", "EARTH_POWER", "PRECIPICE_BLADES", "ORIGIN_PULSE", "DRAGON_ASCENT",
    "SHADOW_BONE", "ROCK_WRECKER", "DOOM_DESIRE", "WATER_SHURIKEN", "FUSION_FLARE",
    "FUSION_BOLT", "FREEZE_SHOCK", "ICE_BURN", "GLACIATE", "MIST_BALL", "LUSTER_PURGE",
    "OBLIVION_WING", "MYSTICAL_FIRE", "MOONGEIST_BEAM", "SUNSTEEL_STRIKE",
    "THUNDER_SHOCK", "BODY_SLAM", "ICY_WIND", "SHADOW_CLAW", "COUNTER", "KARATE_CHOP",
    "LEGACY", "EXCLUSIVE", "EVENT", "COMMUNITY", "HIGH_HORSEPOWER", "BRUTAL_SWING",
    "POLTERGEIST", "LEAF_STORM", "MAGICAL_LEAF", "PAYBACK", "ACROBATICS", "ICICLE_SPEAR",
    "SLIP_STREAM", "SPACIAL_REND", "ROAR_OF_TIME", "CRUSH_GRIP", "MAGMA_STORM",
    "DARK_VOID", "SEARING_SHOT", "BLUE_FLARE", "BOLT_STRIKE", "V_CREATE",
    "BEHEMOTH_BLADE", "BEHEMOTH_BASH", "DYNAMAX_CANNON",
}

# 특정 포켓몬에 한해 항상 레거시로 취급할 대표 기술 (예: 한카리아스 대지의힘)
POKEMON_LEGACY_OVERRIDES = {
    "garchomp": ["EARTH_POWER"],
    "charizard": ["BLAST_BURN", "DRAGON_BREATH", "WING_ATTACK"],
    "venusaur": ["FRENZY_PLANT"],
    "blastoise": ["HYDRO_CANNON"],
    "metagross": ["METEOR_MASH"],
    "rhyperior": ["ROCK_WRECKER"],
    "tyranitar": ["SMACK_DOWN"],
    "dragonite": ["DRACO_METEOR"],
    "salamence": ["OUTRAGE"],
    "hydreigon": ["BRUTAL_SWING"],
    "swampert": ["HYDRO_CANNON"],
    "sceptile": ["FRENZY_PLANT"],
    "blaziken": ["BLAST_BURN"],
    "gardevoir": ["SYNCHRONOISE"],
    "gallade": ["SYNCHRONOISE"],
    "walrein": ["POWDER_SNOW", "ICICLE_SPEAR"],
    "talonflame": ["INCINERATE"],
    "umbreon": ["LAST_RESORT", "PSYCHIC"],
    "sylveon": ["PSYSHOCK"],
    "mamoswine": ["ANCIENT_POWER"],
    "chandelure": ["POLTERGEIST"],
    "conkeldurr": ["BRUTAL_SWING"],
    "ursaluna": ["HIGH_HORSEPOWER"],
    "greninja": ["HYDRO_CANNON"],
    "chesnaught": ["FRENZY_PLANT"],
    "delphox": ["BLAST_BURN"],
    "decidueye": ["FRENZY_PLANT"],
    "incineroar": ["BLAST_BURN"],
    "primarina": ["HYDRO_CANNON"],
    "mewtwo": ["PSYSTRIKE", "SHADOW_BALL"],
    "groudon": ["PRECIPICE_BLADES"],
    "kyogre": ["ORIGIN_PULSE"],
    "rayquaza": ["DRAGON_ASCENT"],
    "giratina": ["SHADOW_FORCE"],
    "dialga": ["ROAR_OF_TIME"],
    "palkia": ["SPACIAL_REND"],
    "lugia": ["AEROBLAST"],
    "hooh": ["SACRED_FIRE"],
    "terrakion": ["SACRED_SWORD"],
    "cobalion": ["SACRED_SWORD"],
    "virizion": ["SACRED_SWORD"],
    "reshiram": ["FUSION_FLARE"],
    "zekrom": ["FUSION_BOLT"],
    "kyurem": ["GLACIATE"],
}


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
    unique = []
    seen = set()
    for mid in move_ids:
        k = norm_key(mid)
        if not k or k in seen:
            continue
        seen.add(k)
        if k not in cache:
            unique.append((k, mid))
    if unique:
        def _work(pair):
            k, mid = pair
            ko = fetch_move_ko(mid)
            return k, (ko or str(mid).replace("_", " ").title())
        with ThreadPoolExecutor(max_workers=8) as ex:
            for k, val in ex.map(_work, unique):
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



# 포획 시 별의모래 보너스 포켓몬 (한글 종명 기준, 기본 100 초과분)
STARDUST_BONUS_KO = {
    # 2100 모래
    "다부니": 2100,
    # 1000 모래
    "나옹(알로라)": 1000, "별가사리": 1000, "아쿠스타": 1000, "진주몽": 1000,
    "깜까미": 1000, "셀러": 1000, "파르셀": 1000,
    # 750 모래
    "깜놀버슬": 750, "뽀록나": 750, "깨봉이": 750, "더스트나": 750,
    # 500 모래
    "파라스": 500, "파라섹트": 500, "나옹": 500, "나옹(가라르)": 500, "페르시온": 500, "페르시온(알로라)": 500,
    "딜리버드": 500, "버섯꼬": 500, "버섯모": 500, "세꿀버리": 500, "비퀸": 500,
    "페라페": 500, "치릴리": 500, "드레디어": 500, "자마젠타": 500,
    "포챠나": 500, "그라에나": 500, "알로라 나옹": 500,
}

# 그림자(Shadow) 활용도가 특히 높은 대표 포켓몬 (PvE 딜러 / PvP 핵심)
SHADOW_HIGH_VALUE = {
    "mewtwo": "레이드 0티어(그림자 우선 육성)",
    "garchomp": "레이드·마스터 최상위(그림자 매우 추천)",
    "metagross": "강철 레이드 최상위(그림자 매우 추천)",
    "rhyperior": "바위 레이드 최상위(그림자 매우 추천)",
    "tyranitar": "악/바위 레이드 최상위(그림자 추천)",
    "dragonite": "드래곤 레이드·PvP 상위(그림자 추천)",
    "salamence": "드래곤 레이드 최상위(그림자 추천)",
    "mamoswine": "얼음/땅 레이드 최상위(그림자 필수급)",
    "chandelure": "고스트/불꽃 레이드 상위(그림자 추천)",
    "conkeldurr": "격투 레이드 최상위(그림자 추천)",
    "machamp": "격투 레이드 상위(그림자 추천)",
    "swampert": "물 레이드·PvP 상위(그림자 추천)",
    "charizard": "불꽃 레이드·PvP 상위(그림자 추천)",
    "venusaur": "풀 레이드·PvP 상위(그림자 추천)",
    "raikou": "전기 레이드 최상위(그림자 추천)",
    "zapdos": "전기 레이드 상위(그림자 추천)",
    "moltres": "불꽃/비행 레이드 상위(그림자 추천)",
    "entei": "불꽃 레이드 상위(그림자 추천)",
    "groudon": "땅 레이드 최상위(그림자 추천)",
    "kyogre": "물 레이드 최상위(그림자 추천)",
    "dialga": "드래곤/강철 상위(그림자 추천)",
    "palkia": "드래곤/물 상위(그림자 추천)",
    "excadrill": "땅/강철 레이드 최상위(그림자 추천)",
    "darmanitan": "불꽃 레이드 최상위(그림자 추천)",
    "electivire": "전기 레이드 상위(그림자 추천)",
    "magnezone": "전기 레이드 상위(그림자 추천)",
    "weavile": "얼음/악 레이드 상위(그림자 추천)",
    "gardevoir": "페어리 레이드 최상위(그림자 추천)",
    "ninetales": "PvP 슈퍼/하이퍼리그 활용(그림자 고려)",
}

def compute_shadow_info(en_species, raid_tier, pvp_tier, pvp_leagues):
    k = norm_key(en_species)
    if k in SHADOW_HIGH_VALUE:
        return True, "그림자 추천", SHADOW_HIGH_VALUE[k]
    if raid_tier == "S":
        return True, "그림자 최우선", "레이드 딜량 +20% 상승 (정화 비추천)"
    if raid_tier == "A":
        return True, "그림자 추천", "레이드 딜러로 정화보다 유리"
    if pvp_tier in ("S", "A") and pvp_leagues:
        return True, "그림자 고려", f"{', '.join(pvp_leagues)}에서 일반/그림자 취향 선택"
    return False, "일반 권장", "그림자 우선순위 낮음"


GYM_DEFENDER_SPECIES = {
    "chansey", "blissey", "snorlax", "slaking", "metagross", "gardevoir",
    "togekiss", "milotic", "lapras", "dragonite", "goodra", "drifblim",
    "umbreon", "clefable", "wobbuffet", "toxapex", "corviknight", "dondozo",
}

EXTRA_EVO_LINKS = {
    "톱치": ["핫삼"],
    "톱치(가라르)": [],
    "모래두지": ["고지"],
    "모래두지(알로라)": ["고지(알로라)"],
    "딥상어동": ["한바이트", "한카리아스"],
    "한바이트": ["한카리아스"],
}

def apply_gym_role_and_raid_fix(en_species, ko_name, raid_tier, pvp_tier, pvp_score):
    k = norm_key(en_species)
    if k in GYM_DEFENDER_SPECIES or any(n in ko_name for n in ("해피너스", "럭키", "잠만보", "게을로")):
        # 체육관 방어 특화 종은 레이드 딜러가 아니므로 레이드 등급을 낮추고 체육관용 역할 부여
        fixed_raid = "C" if k in ("chansey", "blissey", "slaking", "wobbuffet") else min(raid_tier, "B", key=lambda x: {"S":4,"A":3,"B":2,"C":1}.get(x,0))
        role = "체육관용" if pvp_tier not in ("S", "A") else "체육관/PvP"
        return fixed_raid, role, True
    return raid_tier, None, False


MEGA_SPECIES_KO = {
    "이상해꽃": "메가이상해꽃",
    "리자몽": "메가리자몽 X/Y",
    "거북왕": "메가거북왕",
    "독침붕": "메가독침붕",
    "피죤투": "메가피죤투",
    "야도란": "메가야도란",
    "팬텀": "메가팬텀",
    "캥카": "메가캥카",
    "쁘사이저": "메가쁘사이저",
    "갸라도스": "메가갸라도스",
    "프테라": "메가프테라",
    "뮤츠": "메가뮤츠 X/Y",
    "전룡": "메가전룡",
    "강철톤": "메가강철톤",
    "핫삼": "메가핫삼",
    "헤라크로스": "메가헤라크로스",
    "헬가": "메가헬가",
    "마기라스": "메가마기라스",
    "블레이범": "메가블레이범",
    "보스로라": "메가보스로라",
    "요테리": "메가",
    "요가램": "메가요가램",
    "썬더볼트": "메가썬더볼트",
    "다크펫": "메가다크펫",
    "앱솔": "메가앱솔",
    "얼음귀신": "메가얼음귀신",
    "라티아스": "메가라티아스",
    "라티오스": "메가라티오스",
    "가이오가": "원시가이오가",
    "그란돈": "원시그란돈",
    "레쿠쟈": "메가레쿠쟈",
    "이어롭": "메가이어롭",
    "한카리아스": "메가한카리아스",
    "루카리오": "메가루카리오",
    "눈설왕": "메가눈설왕",
    "엘레이드": "메가엘레이드",
    "다부니": "메가다부니",
    "가디안": "메가가디안",
    "디안시": "메가디안시",
    "후딘": "메가후딘",
}


META_OVERRIDES_PATH = Path("meta_overrides.json")

def load_meta_overrides():
    if META_OVERRIDES_PATH.exists():
        try:
            data = json.loads(META_OVERRIDES_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}

def catch_recommendation(raid_tier, pvp_tier, pve_score, pvp_score):
    # 레이드와 PvP를 분리해 과대평가(예: PvP 틈새픽이 종합 필수로 뜨는 현상) 방지
    if raid_tier == "S":
        if pvp_tier in ("S", "A"):
            return "필수", "레이드·PvP 동시 최상위 (고개체·파밍 필수)"
        return "필수", "레이드 최상위 딜러 (파밍 필수)"
    if raid_tier == "A" and pvp_tier == "S":
        return "필수", "레이드 상위 + PvP 최상위 겸용"
    if raid_tier == "A":
        return "추천", "레이드 주력/서브 전력으로 추천"
    if pvp_tier == "S":
        return "추천", "PvP 최상위권 (PvP 유저 추천 / 레이드는 대체)"
    if pvp_tier == "A":
        return "상황별", "PvP 상위권 (리그용 개체 확보 고려)"
    if raid_tier == "B" or pvp_tier == "B":
        return "상황별", "특수 컵·타입 공백 시 활용 가능"
    return "패스", "도감 등록 또는 사탕/별의모래 수급용"


def infer_variety_ko_name(base_ko, slug, is_default):
    if is_default:
        return base_ko
    s = str(slug or "").lower()
    if any(k in s for k in ("-mega", "-gmax", "-totem", "-cap", "-busted", "-gulping", "-gorging")):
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


def is_legacy_move(move_id, moves_meta, gm_elite_set=None, en_species=""):
    s = str(move_id or "").upper()
    if gm_elite_set and s in gm_elite_set:
        return True
    if en_species:
        sp_leg = POKEMON_LEGACY_OVERRIDES.get(norm_key(en_species), [])
        if s in sp_leg:
            return True
    if s in KNOWN_LEGACY_MOVES:
        return True
    meta = moves_meta.get(move_id) or {}
    tags = [str(x).upper() for x in (meta.get("tags") or [])]
    return any("LEGACY" in t or "EXCLUSIVE" in t or "ELITE" in t for t in tags)



# PvPoke gamemaster에 리전폼/특수폼 키가 다르거나 누락될 때 쓰는 안전 폴백 기술 맵 (영문 moveId 기준)
FORM_MOVE_FALLBACKS = {
    "darmanitangalar": {
        "fast": "ICE_FANG",
        "charged": "AVALANCHE",
        "alt": "ICE_PUNCH",
        "fb_fast": "TACKLE",
        "fb_charged": "ICE_PUNCH",
    },
    "darmanitangalarzen": {
        "fast": "ICE_FANG",
        "charged": "OVERHEAT",
        "alt": "ICE_PUNCH",
        "fb_fast": "TACKLE",
        "fb_charged": "ICE_PUNCH",
    },
    "darumakagalar": {
        "fast": "ICE_FANG",
        "charged": "ICE_PUNCH",
        "alt": "ROCK_SLIDE",
        "fb_fast": "TACKLE",
        "fb_charged": "ROCK_SLIDE",
    },
}


TYPE_DEFAULT_FAST = {
    "normal": "TACKLE", "fighting": "COUNTER", "flying": "AIR_SLASH", "poison": "POISON_JAB",
    "ground": "MUD_SHOT", "rock": "ROCK_THROW", "bug": "BUG_BITE", "ghost": "SHADOW_CLAW",
    "steel": "METAL_CLAW", "fire": "FIRE_SPIN", "water": "WATER_GUN", "grass": "RAZOR_LEAF",
    "electric": "THUNDER_SHOCK", "psychic": "CONFUSION", "ice": "FROST_BREATH",
    "dragon": "DRAGON_TAIL", "dark": "SNARL", "fairy": "CHARM",
}

TYPE_DEFAULT_CHARGED = {
    "normal": "BODY_SLAM", "fighting": "DYNAMIC_PUNCH", "flying": "HURRICANE", "poison": "SLUDGE_BOMB",
    "ground": "EARTHQUAKE", "rock": "ROCK_SLIDE", "bug": "X_SCISSOR", "ghost": "SHADOW_BALL",
    "steel": "FLASH_CANNON", "fire": "FLAMETHROWER", "water": "HYDRO_PUMP", "grass": "LEAF_BLADE",
    "electric": "THUNDERBOLT", "psychic": "PSYCHIC", "ice": "ICE_BEAM",
    "dragon": "OUTRAGE", "dark": "FOUL_PLAY", "fairy": "DAZZLING_GLEAM",
}

def lookup_gm_entry_v7(gm_poke_moves, slug, en_species):
    s = str(slug or "").lower()
    en = str(en_species or "").lower()
    candidates = [
        norm_key(s),
        norm_key(s.replace("-", "_")),
        norm_key(en),
    ]
    for reg in ("galar", "alola", "hisui", "paldea"):
        if reg in s:
            candidates.append(norm_key(f"{en}_{reg}"))
            candidates.append(norm_key(f"{en}{reg}"))
    for c in candidates:
        if c and c in gm_poke_moves:
            entry = gm_poke_moves[c]
            if (entry.get("fastMoves") or entry.get("chargedMoves")):
                return entry
    # Prefix match fallback (e.g. darmanitan_galar_standard)
    base_k = norm_key(en)
    reg_hit = next((reg for reg in ("galar", "alola", "hisui", "paldea") if reg in s), "")
    if base_k:
        for k, entry in gm_poke_moves.items():
            if k.startswith(base_k) and (not reg_hit or reg_hit in k):
                if (entry.get("fastMoves") or entry.get("chargedMoves")):
                    return entry
    return gm_poke_moves.get(base_k)

def pick_moves(gm_entry, pvp_moveset, moves_meta, types_en, move_cache, en_species=""):
    type_set = set(t.lower() for t in (types_en or []))
    fast_list = list((gm_entry or {}).get("fastMoves") or [])
    charged_list = list((gm_entry or {}).get("chargedMoves") or [])
    fb_map = FORM_MOVE_FALLBACKS.get(norm_key(en_species)) or {}
    if not fast_list and fb_map.get("fast"):
        fast_list = [fb_map["fast"]]
    if not charged_list and fb_map.get("charged"):
        charged_list = [m for m in (fb_map.get("charged"), fb_map.get("alt"), fb_map.get("fb_charged")) if m]
    if not fast_list:
        t0 = (types_en or ["normal"])[0].lower()
        fast_list = [TYPE_DEFAULT_FAST.get(t0, "TACKLE")]
    if not charged_list:
        t0 = (types_en or ["normal"])[0].lower()
        charged_list = [TYPE_DEFAULT_CHARGED.get(t0, "BODY_SLAM")]
    elite_set = set(str(x).upper() for x in ((gm_entry or {}).get("eliteMoves") or []))
    elite_set.update(str(x).upper() for x in ((gm_entry or {}).get("legacyMoves") or []))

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

    fast_non_leg = [m for m in fast_sorted if not is_legacy_move(m, moves_meta, elite_set, en_species)] or fast_sorted
    charged_non_leg = [m for m in charged_sorted if not is_legacy_move(m, moves_meta, elite_set, en_species)] or charged_sorted

    p_fast = (pvp_moveset[0] if pvp_moveset and len(pvp_moveset) > 0 else "") or (fast_sorted[0] if fast_sorted else "") or fb_map.get("fast", "")
    p_chg = (pvp_moveset[1] if pvp_moveset and len(pvp_moveset) > 1 else "") or (charged_sorted[0] if charged_sorted else "") or fb_map.get("charged", "")
    p_alt = (pvp_moveset[2] if pvp_moveset and len(pvp_moveset) > 2 else "") or (charged_sorted[1] if len(charged_sorted) > 1 else "")

    fb_fast = p_fast if (p_fast and not is_legacy_move(p_fast, moves_meta, elite_set, en_species)) else (fast_non_leg[0] if fast_non_leg else "")
    fb_chg = p_chg if (p_chg and not is_legacy_move(p_chg, moves_meta, elite_set, en_species)) else (charged_non_leg[0] if charged_non_leg else "")

    # 보유한 전체 레거시/엘리트 기술 목록도 별도 추출
    all_leg_ids = []
    for m in list(fast_list) + list(charged_list) + list(elite_set) + list(POKEMON_LEGACY_OVERRIDES.get(norm_key(en_species), [])):
        if m and is_legacy_move(m, moves_meta, elite_set, en_species):
            if m not in all_leg_ids:
                all_leg_ids.append(m)

    ids = [x for x in (p_fast, p_chg, p_alt, fb_fast, fb_chg) if x] + all_leg_ids
    ko_map = translate_moves_ko(ids, move_cache) if ids else {}

    legacy_ko = [ko_map.get(m, m) for m in all_leg_ids]

    def fmt(mid):
        if not mid:
            return "-"
        k = ko_map.get(mid, mid)
        return f"{k}*" if is_legacy_move(mid, moves_meta, elite_set, en_species) else k

    sp_key = norm_key(en_species)
    prio_leg_id = LEGACY_PRIORITY_SPECIES.get(sp_key)
    final_fast = p_fast
    final_chg = p_chg
    final_alt = p_alt
    legacy_is_best = False

    if prio_leg_id:
        # Check if prio_leg_id is in charged_list or all_leg_ids
        if prio_leg_id in charged_list or prio_leg_id in all_leg_ids:
            if final_chg != prio_leg_id:
                if final_chg and final_chg != "-":
                    final_alt = final_chg
                final_chg = prio_leg_id
            legacy_is_best = True
    elif p_chg and is_legacy_move(p_chg, moves_meta, elite_set, en_species):
        # If PvPoke already picked a legacy charged move as primary, mark legacy_is_best
        legacy_is_best = True

    # Ensure fallbackCharged is non-legacy if possible
    fb_chg_final = fb_chg
    if not fb_chg_final or is_legacy_move(fb_chg_final, moves_meta, elite_set, en_species):
        fb_chg_final = charged_non_leg[0] if charged_non_leg else final_alt

    ids2 = [x for x in (final_fast, final_chg, final_alt, fb_fast, fb_chg_final) if x]
    if ids2:
        ko_map.update(translate_moves_ko(ids2, move_cache))

    return {
        "fast": fmt(final_fast),
        "charged": fmt(final_chg),
        "altCharged": fmt(final_alt),
        "fallbackFast": ko_map.get(fb_fast, "-") if fb_fast else "-",
        "fallbackCharged": ko_map.get(fb_chg_final, "-") if fb_chg_final else "-",
        "isLegacy": len(all_leg_ids) > 0,
        "legacyIsBest": legacy_is_best,
        "legacyMoves": [ko_map.get(m, m) for m in all_leg_ids],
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
                    "eliteMoves": p.get("eliteMoves") or [],
                    "legacyMoves": p.get("legacyMoves") or [],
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
                        "eliteMoves": ps.get("eliteMoves") or [],
                        "legacyMoves": ps.get("legacyMoves") or [],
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



LEGACY_PRIORITY_SPECIES = {
    "garchomp": "EARTH_POWER",
    "metagross": "METEOR_MASH",
    "rhyperior": "ROCK_WRECKER",
    "tyranitar": "SMACK_DOWN",
    "swampert": "HYDRO_CANNON",
    "sceptile": "FRENZY_PLANT",
    "blaziken": "BLAST_BURN",
    "charizard": "BLAST_BURN",
    "venusaur": "FRENZY_PLANT",
    "blastoise": "HYDRO_CANNON",
    "hydreigon": "BRUTAL_SWING",
    "chandelure": "POLTERGEIST",
    "conkeldurr": "BRUTAL_SWING",
    "ursaluna": "HIGH_HORSEPOWER",
    "greninja": "HYDRO_CANNON",
    "mewtwo": "PSYSTRIKE",
    "groudon": "PRECIPICE_BLADES",
    "kyogre": "ORIGIN_PULSE",
    "rayquaza": "DRAGON_ASCENT",
    "giratina": "SHADOW_FORCE",
    "dialga": "ROAR_OF_TIME",
    "palkia": "SPACIAL_REND",
    "reshiram": "FUSION_FLARE",
    "zekrom": "FUSION_BOLT",
    "kyurem": "GLACIATE",
}

def compute_pvp_leagues(pvp_entry):
    leagues = []
    if not isinstance(pvp_entry, dict):
        return leagues
    mapping = [
        ("great", "슈퍼리그"),
        ("ultra", "하이퍼리그"),
        ("master", "마스터리그"),
    ]
    for key, label in mapping:
        info = pvp_entry.get(key)
        if info and float(info.get("score", 0) or 0) >= 55.0:
            leagues.append(label)
    if not leagues:
        # Fallback: include top-scoring league if present with decent score
        for key, label in mapping:
            info = pvp_entry.get(key)
            if info and float(info.get("score", 0) or 0) >= 40.0:
                leagues.append(label)
    return leagues

def build_full_chain_map(pre_evo):
    # pre_evo: parent -> [children]
    memo = {}
    visiting = set()

    def dfs(node):
        if node in memo:
            return memo[node]
        if node in visiting:
            return [node]
        visiting.add(node)
        chain = [node]
        for ch in pre_evo.get(node, []) or []:
            for sub in dfs(ch):
                if sub not in chain:
                    chain.append(sub)
        visiting.remove(node)
        memo[node] = chain
        return chain

    all_nodes = set(pre_evo.keys())
    for chs in pre_evo.values():
        for ch in (chs or []):
            all_nodes.add(ch)

    # Build undirected connected components for full family search
    adj = {n: set() for n in all_nodes}
    for p, chs in pre_evo.items():
        for c in (chs or []):
            adj.setdefault(p, set()).add(c)
            adj.setdefault(c, set()).add(p)

    comp_map = {}
    for n in all_nodes:
        if n in comp_map:
            continue
        stack = [n]
        comp = []
        seen = set()
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            comp.append(cur)
            for nxt in adj.get(cur, ()):
                if nxt not in seen:
                    stack.append(nxt)
        for member in comp:
            comp_map[member] = comp

    descendants_map = {n: dfs(n) for n in all_nodes}
    return comp_map, descendants_map

def main():
    overrides = {}
    if OVERRIDES_PATH.exists():
        try:
            overrides = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
        except Exception:
            overrides = {}
    meta_ov = load_meta_overrides()
    for m in (meta_ov.get("extraLegacyMoves") or []):
        if m:
            KNOWN_LEGACY_MOVES.add(str(m).upper())
    for g in (meta_ov.get("extraGymDefenders") or []):
        if g:
            GYM_DEFENDER_SPECIES.add(norm_key(g))
    for k_name, m_label in (meta_ov.get("extraMegaSpecies") or {}).items():
        if k_name and m_label:
            MEGA_SPECIES_KO[str(k_name)] = str(m_label)
    for k_name, dust in (meta_ov.get("extraStardustBonus") or {}).items():
        if k_name:
            STARDUST_BONUS_KO[str(k_name)] = int(dust or 0)
    for sp_k, mv_id in (meta_ov.get("legacyPrioritySpecies") or {}).items():
        if sp_k and mv_id:
            LEGACY_PRIORITY_SPECIES[norm_key(sp_k)] = str(mv_id).upper()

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

    # 정방향 pre_evo (부모 -> 자식 리스트)
    pre_evo = {}
    for r in poke_entries:
        evo_from = r.get("evo_from_en")
        if not evo_from:
            continue
        reg_match = next((ko_reg for eng, ko_reg in REGION_SUFFIX_KO.items() if f"-{eng}" in r["poke_slug"]), None)
        parent = (en_region_ko.get((evo_from, reg_match)) if reg_match else None) or en_default_ko.get(evo_from)
        child = r["ko_name"]
        if parent and child != parent:
            cur = pre_evo.setdefault(parent, [])
            if child not in cur:
                cur.append(child)

    for parent, children in EXTRA_EVO_LINKS.items():
        if not children:
            continue
        cur = pre_evo.setdefault(parent, [])
        for ch in children:
            if ch not in cur:
                cur.append(ch)
    comp_map, descendants_map = build_full_chain_map(pre_evo)
    gm_poke_moves, gm_moves_meta = load_gamemaster()
    pvp_map = load_pvp_rankings()

    max_pve = max((v["pve_power"] for v in poke_entries), default=1.0)
    # First pass: compute base scores & pvpLeagues
    raw_items = []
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
        gm_entry = lookup_gm_entry_v7(gm_poke_moves, info["poke_slug"], info["en_species"])

        pvp_score = max((v.get("score", 0) for v in pvp_entry.values()), default=0.0)
        pve_score = (info["pve_power"] / max_pve) * 100.0
        pvp_tier = score_to_tier(pvp_score) if pvp_score > 0 else "C"
        raid_tier = score_to_tier(pve_score)

        moveset = []
        for lg in ("master", "ultra", "great"):
            if lg in pvp_entry and pvp_entry[lg].get("moveset"):
                moveset = pvp_entry[lg]["moveset"]
                break

        slug_fb_key = norm_key(info["poke_slug"])
        mv = pick_moves(gm_entry, moveset, gm_moves_meta, info["types_en"], move_cache, slug_fb_key if slug_fb_key in FORM_MOVE_FALLBACKS else info["en_species"])

        ov = overrides.get(ko_name) or overrides.get(str(dex)) or {}
        fast = ov.get("fast") or mv["fast"]
        charged = ov.get("charged") or mv["charged"]
        alt_charged = ov.get("altCharged") or mv["altCharged"]
        if ov.get("raidTier"):
            raid_tier = ov["raidTier"]

        raid_tier, gym_role, is_gym = apply_gym_role_and_raid_fix(info["en_species"], ko_name, raid_tier, pvp_tier, pvp_score)
        if is_gym:
            pve_score = min(pve_score, 35.0)
        tier = raid_tier if pve_score >= pvp_score else pvp_tier
        role = gym_role or ("레이드/PvP" if (raid_tier in ("S", "A") and pvp_tier in ("S", "A")) else (
            "레이드" if pve_score >= pvp_score else ("PvP" if pvp_score > 0 else "도감용")
        ))
        keep_count = 6 if tier == "S" else (3 if tier == "A" else (2 if tier == "B" else 1))
        catch_label, catch_reason = catch_recommendation(raid_tier, pvp_tier, pve_score, pvp_score)
        shadow_useful, shadow_label, shadow_note = compute_shadow_info(info["en_species"], raid_tier, pvp_tier, compute_pvp_leagues(pvp_entry))
        stardust_val = STARDUST_BONUS_KO.get(ko_name, 0)

        # evoBefore / evoAfter 계산
        evo_before = [p for p, children in pre_evo.items() if ko_name in children]
        evo_after = list(pre_evo.get(ko_name, []))

        pvp_leagues = compute_pvp_leagues(pvp_entry)
        raw_items.append({
            "dex": dex,
            "name": ko_name,
            "formLabel": form_label_from_name(ko_name),
            "region": info["region_ko"],
            "tier": tier,
            "role": role,
            "keepCount": keep_count,
            "catchLabel": catch_label,
            "catchReason": catch_reason,
            "stardust": stardust_val,
            "shadowUseful": shadow_useful,
            "shadowLabel": shadow_label,
            "shadowNote": shadow_note,
            "fast": fast or "-",
            "charged": charged or "-",
            "altCharged": alt_charged or "-",
            "fallbackFast": mv["fallbackFast"],
            "fallbackCharged": mv["fallbackCharged"],
            "isLegacy": mv["isLegacy"],
            "legacyIsBest": mv.get("legacyIsBest", False),
            "legacyMoves": mv["legacyMoves"],
            "types": info["types_ko"],
            "goReleased": True,
            "megaEligible": ko_name in MEGA_SPECIES_KO,
            "megaLabel": MEGA_SPECIES_KO.get(ko_name, ""),
            "raidTier": raid_tier,
            "pvpTier": pvp_tier,
            "pvpLeagues": pvp_leagues,
            "pveScore": round(pve_score, 1),
            "pvpScore": round(pvp_score, 1),
            "evoBefore": evo_before,
            "evoAfter": evo_after,
        })

    catch_rank = {"필수": 4, "추천": 3, "상황별": 2, "패스": 1}
    by_name = {it["name"]: it for it in raw_items}
    for it in raw_items:
        fam = list(comp_map.get(it["name"], [it["name"]]))
        base_n = re.sub(r"\([^)]+\)", "", it["name"]).strip()
        reg_m = re.search(r"\(([^)]+)\)", it["name"])
        reg_s = reg_m.group(1) if reg_m else ""
        for other in raw_items:
            on = other["name"]
            if on in fam:
                continue
            o_base = re.sub(r"\([^)]+\)", "", on).strip()
            o_reg_m = re.search(r"\(([^)]+)\)", on)
            o_reg_s = o_reg_m.group(1) if o_reg_m else ""
            if reg_s == o_reg_s and (on in evo_after or it["name"] in (other.get("evoAfter") or [])):
                fam.append(on)
        best_member = it
        best_r = catch_rank.get(it["catchLabel"], 0)
        for m_name in fam:
            m_it = by_name.get(m_name)
            if m_it:
                r = catch_rank.get(m_it["catchLabel"], 0)
                if r > best_r:
                    best_r = r
                    best_member = m_it
        tier_rank = {"S": 4, "A": 3, "B": 2, "C": 1}
        if best_member["name"] != it["name"] and best_r >= 2:
            it["rawTier"] = it["tier"]
            it["inheritedCatchLabel"] = best_member["catchLabel"]
            it["inheritedCatchFrom"] = best_member["name"]
            it["catchLabel"] = best_member["catchLabel"]
            it["catchReason"] = f"최종진화 {best_member['name']} 기준 {best_member['catchLabel']} (진화용 확보)"
            if tier_rank.get(best_member.get("tier", "C"), 0) > tier_rank.get(it.get("tier", "C"), 0):
                it["tier"] = best_member["tier"]
            if tier_rank.get(best_member.get("raidTier", "C"), 0) > tier_rank.get(it.get("raidTier", "C"), 0):
                it["raidTier"] = best_member["raidTier"]
            if tier_rank.get(best_member.get("pvpTier", "C"), 0) > tier_rank.get(it.get("pvpTier", "C"), 0):
                it["pvpTier"] = best_member["pvpTier"]
            if int(best_member.get("keepCount") or 1) > int(it.get("keepCount") or 1):
                it["rawKeepCount"] = it.get("keepCount") or 1
                it["keepCount"] = int(best_member.get("keepCount") or 1)
                it["inheritedKeepFrom"] = best_member["name"]
        else:
            it["rawTier"] = it["tier"]
            it["inheritedCatchLabel"] = None
            it["inheritedCatchFrom"] = None
            it["inheritedKeepFrom"] = None
        it["evoFamily"] = [m for m in fam if m != it["name"]]
        tiers.append(it)

    present_dex = {t["dex"] for t in tiers}
    for d in range(1, 1026):
        if d not in present_dex:
            tiers.append({
                "dex": d,
                "name": f"도감 #{d}",
                "formLabel": "원종",
                "region": infer_region(d),
                "tier": "C",
                "rawTier": "C",
                "role": "도감용",
                "keepCount": 1,
                "catchLabel": "패스",
                "catchReason": "데이터 보완 대기 중",
                "stardust": 0,
                "shadowUseful": False,
                "shadowLabel": "일반 권장",
                "shadowNote": "",
                "fast": "-",
                "charged": "-",
                "altCharged": "-",
                "fallbackFast": "-",
                "fallbackCharged": "-",
                "isLegacy": False,
                "legacyIsBest": False,
                "legacyMoves": [],
                "types": [],
                "goReleased": True,
                "megaEligible": False,
                "megaLabel": "",
                "raidTier": "C",
                "pvpTier": "C",
                "pvpLeagues": [],
                "pveScore": 0.0,
                "pvpScore": 0.0,
                "evoBefore": [],
                "evoAfter": [],
                "evoFamily": [],
                "inheritedCatchLabel": None,
                "inheritedCatchFrom": None,
                "inheritedKeepFrom": None,
            })
    tiers.sort(key=lambda x: (x["dex"], 0 if "(" not in x["name"] else 1, x["name"]))

    out = {
        "version": datetime.now(timezone.utc).strftime("%Y.%m-auto-v10"),
        "updatedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "count": len(tiers),
        "preEvoMap": pre_evo,
        "tiers": tiers,
    }
    DB_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    save_move_cache(move_cache)
    print(f"[DONE] Saved auto-v10: {len(tiers)} entries | GM pokemon={len(gm_poke_moves)} moves={len(gm_moves_meta)} pvp_keys={len(pvp_map)}")


if __name__ == "__main__":
    main()
