#!/usr/bin/env python3
"""
Coletor de dados em tempo real para o Monitor Público de Alagamentos SP.

Fontes consultadas (todas públicas, sem chave de API):
1. CGE-SP: https://www.cgesp.org/v3/alagamentos.jsp
2. Open-Meteo API: https://api.open-meteo.com/v1/forecast (4 pontos-chave da bacia)
3. SAISP / FCTH (avisos públicos de rios): https://www.saisp.br/geral/avisos.jsp
   (Nota: telemetria /geral/processo.jsp exige login HTTP 401.)
4. RainViewer API: https://api.rainviewer.com/public/weather-maps.json

Saída: docs/data/status.json (escrita atômica e tolerante a falhas por fonte).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Configurações gerais e caminhos
# ---------------------------------------------------------------------------

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_PATH = ROOT_DIR / "docs" / "data" / "status.json"
GEOCODE_CACHE_PATH = ROOT_DIR / "scripts" / "geocode_cache.json"

USER_AGENT = (
    "MonitorAlagamentoSP/1.0 (+https://github.com/; contato informativo publico)"
)
HTTP_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.5",
}

CGE_URL = "https://www.cgesp.org/v3/alagamentos.jsp"
OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
SAISP_AVISOS_URL = "https://www.saisp.br/geral/avisos.jsp"
RAINVIEWER_URL = "https://api.rainviewer.com/public/weather-maps.json"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

MAX_NOMINATIM_PER_RUN = 4
NOMINATIM_NEGATIVE_TTL_DAYS = 7

try:
    BRT_TZ = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:
    BRT_TZ = timezone(timedelta(hours=-3), name="BRT")

# Pontos-chave de monitoramento de chuva (Open-Meteo)
RAIN_STATIONS = [
    {
        "id": "guarulhos",
        "name": "Guarulhos (Centro / Dutra)",
        "short_name": "Guarulhos",
        "lat": -23.4543,
        "lon": -46.5337,
    },
    {
        "id": "marginal_tiete",
        "name": "Marginal Tietê / Ponte das Bandeiras",
        "short_name": "Marginal Tietê",
        "lat": -23.5162,
        "lon": -46.6290,
    },
    {
        "id": "marginal_pinheiros",
        "name": "Marginal Pinheiros / Faria Lima",
        "short_name": "Marginal Pinheiros",
        "lat": -23.5750,
        "lon": -46.6930,
    },
    {
        "id": "zona_leste",
        "name": "Zona Leste (Penha / Aricanduva)",
        "short_name": "Zona Leste",
        "lat": -23.5405,
        "lon": -46.5120,
    },
]

# Códigos meteorológicos WMO -> descrição PT-BR e ícone semântico
WMO_CODES: dict[int, tuple[str, str]] = {
    0: ("Céu limpo", "clear"),
    1: ("Predomínio de sol", "partly_cloudy"),
    2: ("Parcialmente nublado", "partly_cloudy"),
    3: ("Nublado", "cloudy"),
    45: ("Neblina", "fog"),
    48: ("Nevoeiro", "fog"),
    51: ("Garoa fraca", "drizzle"),
    53: ("Garoa moderada", "drizzle"),
    55: ("Garoa forte", "drizzle"),
    56: ("Garoa congelante", "drizzle"),
    57: ("Garoa forte", "drizzle"),
    61: ("Chuva fraca", "rain"),
    63: ("Chuva moderada", "rain"),
    65: ("Chuva forte", "heavy_rain"),
    66: ("Chuva congelante", "rain"),
    67: ("Chuva forte", "heavy_rain"),
    80: ("Pancadas fracas", "rain"),
    81: ("Pancadas moderadas", "rain"),
    82: ("Pancadas fortes", "heavy_rain"),
    95: ("Tempestade", "storm"),
    96: ("Tempestade com granizo", "storm"),
    99: ("Tempestade severa", "storm"),
}

# ---------------------------------------------------------------------------
# Dicionários fixos de classificação de corredores e coordenadas aproximadas
# ---------------------------------------------------------------------------

MARGINAL_TIETE_PATTERNS = [
    "MORVAN DIAS DE FIGUEIREDO",
    "CASTELO BRANCO",
    "OTAVIANO ALVES DE LIMA",
    "CONDESSA ELIZABETH DE ROBIANO",
    "ELIZABETH DE ROBIANO",
    "EMBAIXADOR MACEDO SOARES",
    "MACEDO SOARES",
    "MARGINAL TIETE",
    "PTE DAS BANDEIRAS",
    "PONTE DAS BANDEIRAS",
    "PTE PRES DUTRA",
    "PTE DO TATUAPE",
    "PTE ARICANDUVA",
    "PTE VILA GUILHERME",
    "PTE DA VILA MARIA",
    "PTE JANIO QUADROS",
    "PTE DO LIMAO",
    "PTE DA CASA VERDE",
    "PTE ATTILIO FONTANA",
    "PTE DO PIQUERI",
    "PTE DOS REMEDIOS",
    "PTE FREGUESIA DO O",
    "PTE CRUZEIRO DO SUL",
    "MARQ DE SAO VICENTE",
    "MARQUES DE SAO VICENTE",
    "MOYSES ROYSEN",
]

MARGINAL_PINHEIROS_PATTERNS = [
    "NACOES UNIDAS",
    "MAGALHAES DE CASTRO",
    "MARGINAL PINHEIROS",
    "MARGINAL DO RIO PINHEIROS",
    "ENG BILLINGS",
    "GUIDO CALOI",
    "FARIA LIMA",
    "JUSCELINO KUBITSCHEK",
    "PTE CIDADE UNIVERSITARIA",
    "PTE CID UNIVERSITARIA",
    "PTE EUSEBIO MATOSO",
    "PTE OCTAVIO FRIAS",
    "PTE ESTAIADA",
    "PTE DO MORUMBI",
    "PTE DO SOCORRO",
    "PTE CIDADE JARDIM",
    "PTE JAGUARE",
    "PTE BERNARDO GOLDFARB",
    "PTE JOAO DIAS",
    "PTE TRANSAMERICA",
    "PTE LAGUNA",
    "PTE ITAPAIUNA",
]

GUARULHOS_AXIS_PATTERNS = [
    "PRES DUTRA",
    "PRESIDENTE DUTRA",
    "AYRTON SENNA",
    "AIRTON SENNA",
    "FERNAO DIAS",
    "ASSIS RIBEIRO",
    "GUARULHOS",
    "EDU CHAVES",
    "GUAPIRA",
    "GABRIELA MISTRAL",
    "JACU PESSEGO",
    "HELIOPOLIS",
    "TRABALHADORES",
]

ZONA_LESTE_PATTERNS = [
    "ARICANDUVA",
    "RADIAL LESTE",
    "ALCANTARA MACHADO",
    "CELSO GARCIA",
    "SALIM FARAH MALUF",
    "ANHAIA MELLO",
    "JACU PESSEGO",
    "MARECHAL TITO",
    "SAO MIGUEL",
    "AMADOR BUENO DA VEIGA",
    "TIQUATIRA",
    "CONDE DE FRONTIN",
    "PAES DE BARROS",
    "SAPOPEMBA",
    "ITAPURA",
    "REGENTE FEIJO",
    "ORATORIO",
    "RIO DAS PEDRAS",
    "MATEO BEI",
    "ITAQUERA",
    "PENHA",
    "MOOCA",
    "TATUAPE",
]

# Mapa fixo de marcos, pontes e trechos das Marginais e vias críticas (ordem: mais específico primeiro)
LANDMARK_COORDS: list[tuple[str, float, float]] = [
    # Marginal Tietê — Pontes e trechos (Oeste -> Leste)
    ("PTE DOS REMEDIOS", -23.5174, -46.7438),
    ("PTE ATTILIO FONTANA", -23.5131, -46.7279),
    ("PTE DO PIQUERI", -23.5091, -46.7069),
    ("PTE FREGUESIA DO O", -23.5098, -46.6929),
    ("PTE DO LIMAO", -23.5142, -46.6708),
    ("PTE DA CASA VERDE", -23.5176, -46.6524),
    ("PTE DAS BANDEIRAS", -23.5173, -46.6317),
    ("PTE CRUZEIRO DO SUL", -23.5180, -46.6251),
    ("PTE DA VILA GUILHERME", -23.5198, -46.6095),
    ("PTE VILA GUILHERME", -23.5198, -46.6095),
    ("PTE JANIO QUADROS", -23.5205, -46.5973),
    ("PTE DA VILA MARIA", -23.5205, -46.5973),
    ("PTE PRES DUTRA", -23.5228, -46.5836),
    ("PTE DO TATUAPE", -23.5262, -46.5761),
    ("PTE ARICANDUVA", -23.5236, -46.5542),
    ("BARRAGEM DA PENHA", -23.5048, -46.5345),
    ("AV MORVAN DIAS DE FIGUEIREDO", -23.5195, -46.6050),
    ("AV PRES CASTELO BRANCO", -23.5190, -46.6430),
    ("AV OTAVIANO ALVES DE LIMA", -23.5105, -46.6880),
    ("AV CONDESSA ELIZABETH DE ROBIANO", -23.5250, -46.5650),
    ("AV EMBAIXADOR MACEDO SOARES", -23.5140, -46.7220),
    ("AV MOYSES ROYSEN", -23.5185, -46.6155),
    # Marginal Pinheiros — Pontes e trechos (Norte -> Sul)
    ("PTE JAGUARE", -23.5480, -46.7315),
    ("PTE CIDADE UNIVERSITARIA", -23.5567, -46.7155),
    ("PTE CID UNIVERSITARIA", -23.5567, -46.7155),
    ("PTE EUSEBIO MATOSO", -23.5707, -46.7010),
    ("PTE CIDADE JARDIM", -23.5880, -46.6939),
    ("PTE CID JARDIM", -23.5880, -46.6939),
    ("R GUARARAPES", -23.6062, -46.6962),
    ("R FLORIDA", -23.6090, -46.6975),
    ("PTE ESTAIADA", -23.6129, -46.6991),
    ("PTE OCTAVIO FRIAS", -23.6129, -46.6991),
    ("PTE DO MORUMBI", -23.6213, -46.7016),
    ("PTE JOAO DIAS", -23.6432, -46.7176),
    ("PTE TRANSAMERICA", -23.6531, -46.7186),
    ("PTE DO SOCORRO", -23.6714, -46.7124),
    ("AV DAS NACOES UNIDAS", -23.6030, -46.6960),
    ("AV MAGALHAES DE CASTRO", -23.5910, -46.6955),
    ("AV BRIG FARIA LIMA", -23.5750, -46.6895),
    ("AV PRES JUSCELINO KUBITSCHEK", -23.5912, -46.6845),
    # Corredores Zona Oeste / Barra Funda / Lapa / Casa Verde
    ("PC PASCOAL MARTINS", -23.5204, -46.6691),
    ("PC JACOMO ZANELA", -23.5238, -46.6815),
    ("AV MARQ DE SAO VICENTE", -23.5210, -46.6745),
    ("AV MARQUES DE SAO VICENTE", -23.5210, -46.6745),
    ("AV ANTARTICA", -23.5262, -46.6710),
    ("AV ANTONIO MUNHOZ BONILHA", -23.5055, -46.6805),
    ("AV NSRA DO O", -23.5048, -46.6778),
    ("AV ORDEM E PROGRESSO", -23.5112, -46.6672),
    ("R DOMINGOS MARCHETTI", -23.5078, -46.6745),
    ("AV COMEN MARTINELLI", -23.5092, -46.6762),
    # Corredores Zona Leste e Eixo Guarulhos–SP
    ("AV ARICANDUVA", -23.5620, -46.5125),
    ("AV RADIAL LESTE", -23.5415, -46.5765),
    ("AV ALCANTARA MACHADO", -23.5495, -46.6050),
    ("AV CELSO GARCIA", -23.5365, -46.5880),
    ("AV SALIM FARAH MALUF", -23.5535, -46.5775),
    ("AV ANHAIA MELLO", -23.5835, -46.5645),
    ("AV DR ASSIS RIBEIRO", -23.4955, -46.5130),
    ("AV GABRIELA MISTRAL", -23.5140, -46.5445),
    ("AV AMADOR BUENO DA VEIGA", -23.5215, -46.5160),
    ("AV SAO MIGUEL", -23.5050, -46.4730),
    ("AV MARECHAL TITO", -23.4965, -46.4320),
    ("AV JACU PESSEGO", -23.5520, -46.4470),
    ("ROD PRES DUTRA", -23.4895, -46.5595),
    ("ROD AYRTON SENNA", -23.4880, -46.5180),
    ("ROD FERNAO DIAS", -23.4650, -46.5820),
    # Outros corredores recorrentes em SP
    ("AV PAULISTA", -23.5614, -46.6559),
    ("AV SANTOS DUMONT", -23.5225, -46.6285),
    ("AV TIRADENTES", -23.5290, -46.6318),
    ("AV DO ESTADO", -23.5465, -46.6255),
    ("AV VINTE E TRES DE MAIO", -23.5680, -46.6415),
    ("AV 23 DE MAIO", -23.5680, -46.6415),
    ("R SERGIO TOMAS", -23.5245, -46.6418),
    ("R GLICERIO", -23.5555, -46.6302),
    ("AV GIOVANNI GRONCHI", -23.6195, -46.7365),
    ("AV SANTO AMARO", -23.6105, -46.6780),
    ("AV DOS BANDEIRANTES", -23.6125, -46.6710),
    ("AV INTERLAGOS", -23.6815, -46.6865),
    ("AV WASHINGTON LUIS", -23.6350, -46.6665),
    ("AV PROFESSOR ABRAHAO DE MORAIS", -23.6210, -46.6275),
    ("R JOSE BERNARDO PINTO", -23.5112, -46.6058),
]

# Centróides das 32 subprefeituras de São Paulo (fallback offline garantido)
SUBPREFEITURA_COORDS: dict[str, tuple[float, float]] = {
    "ARICANDUVA": (-23.5685, -46.5190),
    "ARICANDUVA/FORMOSA/CARRAO": (-23.5685, -46.5190),
    "BUTANTA": (-23.5710, -46.7270),
    "CAMPO LIMPO": (-23.6490, -46.7590),
    "CAPELA DO SOCORRO": (-23.7020, -46.7040),
    "CASA VERDE": (-23.5060, -46.6560),
    "CASA VERDE/CACHOEIRINHA": (-23.5060, -46.6560),
    "CIDADE ADEMAR": (-23.6710, -46.6560),
    "CIDADE TIRADENTES": (-23.5960, -46.4020),
    "ERMELINO MATARAZZO": (-23.4950, -46.4800),
    "FREGUESIA DO O": (-23.4940, -46.7010),
    "FREGUESIA/BRASILANDIA": (-23.4940, -46.7010),
    "GUAIANASES": (-23.5420, -46.4100),
    "IPIRANGA": (-23.5930, -46.6060),
    "ITAIM PAULISTA": (-23.5010, -46.3990),
    "ITAQUERA": (-23.5410, -46.4560),
    "JABAQUARA": (-23.6450, -46.6410),
    "JACANA/TREMEMBE": (-23.4650, -46.5820),
    "LAPA": (-23.5220, -46.7030),
    "M BOI MIRIM": (-23.6800, -46.7680),
    "M'BOI MIRIM": (-23.6800, -46.7680),
    "MOOCA": (-23.5530, -46.5970),
    "PARELHEIROS": (-23.8260, -46.7280),
    "PENHA": (-23.5230, -46.5410),
    "PERUS": (-23.4060, -46.7430),
    "PINHEIROS": (-23.5670, -46.6930),
    "PIRITUBA": (-23.4880, -46.7280),
    "PIRITUBA/JARAGUA": (-23.4880, -46.7280),
    "SANTANA": (-23.5020, -46.6250),
    "SANTANA/TUCURUVI": (-23.5020, -46.6250),
    "SANTO AMARO": (-23.6520, -46.7080),
    "SAO MATEUS": (-23.6080, -46.4760),
    "SAO MIGUEL": (-23.4980, -46.4430),
    "SAO MIGUEL PAULISTA": (-23.4980, -46.4430),
    "SAPOPEMBA": (-23.6020, -46.5100),
    "SE": (-23.5505, -46.6333),
    "VILA MARIA": (-23.5140, -46.5920),
    "VILA MARIA/ VILA GUILHERME": (-23.5140, -46.5920),
    "VILA MARIA/VILA GUILHERME": (-23.5140, -46.5920),
    "VILA MARIANA": (-23.5890, -46.6350),
    "VILA PRUDENTE": (-23.5850, -46.5810),
}

REGION_COORDS: dict[str, tuple[float, float]] = {
    "ZONA NORTE": (-23.4880, -46.6330),
    "CENTRO": (-23.5505, -46.6333),
    "ZONA OESTE": (-23.5530, -46.7050),
    "ZONA LESTE": (-23.5390, -46.4850),
    "ZONA SUL": (-23.6500, -46.6900),
    "ZONA SUDESTE": (-23.5880, -46.5950),
}

# Rios principais monitorados no SAISP que elevam Verde -> Amarelo em ALERTA/EMERGENCIA
SAISP_MAIN_RIVER_KEYWORDS = [
    "TIETE",
    "PENHA",
    "PINHEIROS",
    "TAMANDUATEI",
    "TAMAND",
    "ARICANDUVA",
]

SAISP_LEVEL_MAP = {
    "EM": ("EMERGENCIA", 3),
    "AL": ("ALERTA", 2),
    "AT": ("ATENCAO", 1),
    "NO": ("NORMAL", 0),
}


# ---------------------------------------------------------------------------
# Utilitários de texto e tempo
# ---------------------------------------------------------------------------

def normalize_text(value: str) -> str:
    """Remove acentos, converte para maiúsculas e normaliza espaços."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", without_accents).strip().upper()


def clean_space(value: str) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def now_timestamps() -> tuple[datetime, datetime]:
    now_utc = datetime.now(timezone.utc)
    now_brt = now_utc.astimezone(BRT_TZ)
    return now_utc, now_brt


# ---------------------------------------------------------------------------
# Cache local de geocodificação (resiliência no GitHub Actions)
# ---------------------------------------------------------------------------

def load_geocode_cache() -> dict[str, dict[str, Any]]:
    if not GEOCODE_CACHE_PATH.exists():
        return {}
    try:
        data = json.loads(GEOCODE_CACHE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_geocode_cache(cache: dict[str, dict[str, Any]]) -> None:
    GEOCODE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = GEOCODE_CACHE_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(cache, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_path, GEOCODE_CACHE_PATH)


def apply_deterministic_jitter(
    lat: float, lon: float, key: str, seen_coords: dict[tuple[float, float], int]
) -> tuple[float, float]:
    """Aplica micro-deslocamento determinístico se já houver marcador no mesmo ponto."""
    rounded = (round(lat, 5), round(lon, 5))
    count = seen_coords.get(rounded, 0)
    seen_coords[rounded] = count + 1
    if count == 0:
        return round(lat, 6), round(lon, 6)

    digest = int(hashlib.md5(key.encode("utf-8")).hexdigest()[:8], 16)
    angle = ((digest % 360) + count * 67) * (math.pi / 180.0)
    radius = 0.0011 * (1 + (count - 1) // 6)
    return round(lat + math.sin(angle) * radius, 6), round(
        lon + math.cos(angle) * radius, 6
    )


def nominatim_lookup(
    via: str, bairro: str, session: requests.Session
) -> tuple[float, float] | None:
    """Consulta pontual e educada ao Nominatim (restrita à RMSP)."""
    query = f"{via}, {bairro}, São Paulo, SP, Brasil"
    params = {
        "q": query,
        "format": "json",
        "limit": 1,
        "countrycodes": "br",
        "viewbox": "-46.85,-23.35,-46.30,-23.85",
        "bounded": 1,
    }
    try:
        resp = session.get(
            NOMINATIM_URL, params=params, headers=HTTP_HEADERS, timeout=6
        )
        if resp.status_code != 200:
            return None
        results = resp.json()
        if not results:
            return None
        lat = float(results[0]["lat"])
        lon = float(results[0]["lon"])
        if -23.95 <= lat <= -23.30 and -46.90 <= lon <= -46.25:
            return round(lat, 6), round(lon, 6)
    except Exception:
        return None
    return None


def resolve_coordinates(
    via: str,
    referencia: str,
    bairro: str,
    regiao: str,
    ativo: bool,
    cache: dict[str, dict[str, Any]],
    nominatim_budget: dict[str, int],
    session: requests.Session,
    now_utc: datetime,
) -> tuple[float, float, str, bool]:
    """
    Resolve coordenadas aproximadas em camadas:
    1) Dicionário fixo de pontes, trechos das Marginais e vias críticas (0 requisições).
    2) Cache local reutilizável no repositório (scripts/geocode_cache.json).
    3) Lookup pontual no Nominatim apenas para pontos ATIVOS não cobertos, limitado por execução.
    4) Centróide da subprefeitura / região (fallback 100% offline).
    """
    combined = normalize_text(f"{referencia} {via}")
    for pattern, lat, lon in LANDMARK_COORDS:
        if pattern in combined:
            return lat, lon, "landmark", False

    cache_key = normalize_text(f"{via} | {bairro}")
    cache_dirty = False
    cached = cache.get(cache_key)
    if cached:
        if cached.get("lat") is not None and cached.get("lon") is not None:
            return float(cached["lat"]), float(cached["lon"]), "geocoded", False
        # Cache negativo válido por alguns dias para evitar repetir consultas infrutíferas
        checked_at = cached.get("checked_at")
        if checked_at:
            try:
                dt = datetime.fromisoformat(checked_at)
                if now_utc - dt < timedelta(days=NOMINATIM_NEGATIVE_TTL_DAYS):
                    cached = {"skip_lookup": True}
            except ValueError:
                pass

    if (
        ativo
        and not (cached and cached.get("skip_lookup"))
        and nominatim_budget["remaining"] > 0
        and via
    ):
        if nominatim_budget["used"] > 0:
            time.sleep(1.1)
        nominatim_budget["remaining"] -= 1
        nominatim_budget["used"] += 1
        coords = nominatim_lookup(via, bairro, session)
        if coords:
            cache[cache_key] = {
                "lat": coords[0],
                "lon": coords[1],
                "checked_at": now_utc.isoformat(),
            }
            return coords[0], coords[1], "geocoded", True
        cache[cache_key] = {
            "lat": None,
            "lon": None,
            "checked_at": now_utc.isoformat(),
        }
        cache_dirty = True

    bairro_norm = normalize_text(bairro)
    if bairro_norm in SUBPREFEITURA_COORDS:
        lat, lon = SUBPREFEITURA_COORDS[bairro_norm]
        return lat, lon, "subprefeitura", cache_dirty
    for sub_key, (lat, lon) in SUBPREFEITURA_COORDS.items():
        if sub_key in bairro_norm or bairro_norm in sub_key:
            return lat, lon, "subprefeitura", cache_dirty

    regiao_norm = normalize_text(regiao)
    lat, lon = REGION_COORDS.get(regiao_norm, (-23.5505, -46.6333))
    return lat, lon, "subprefeitura", cache_dirty


# ---------------------------------------------------------------------------
# Classificação de corredores monitorados
# ---------------------------------------------------------------------------

def classify_corridor(
    via: str, referencia: str, sentido: str, bairro: str, regiao: str
) -> tuple[bool, str]:
    text = normalize_text(f"{via} {referencia} {sentido}")
    regiao_norm = normalize_text(regiao)
    bairro_norm = normalize_text(bairro)

    for pat in MARGINAL_TIETE_PATTERNS:
        if pat in text:
            return True, "Marginal Tietê"

    for pat in MARGINAL_PINHEIROS_PATTERNS:
        if pat in text:
            return True, "Marginal Pinheiros"

    for pat in GUARULHOS_AXIS_PATTERNS:
        if pat in text:
            return True, "Eixo Guarulhos–SP"

    if regiao_norm == "ZONA LESTE":
        return True, "Zona Leste"

    for pat in ZONA_LESTE_PATTERNS:
        if pat in text or pat in bairro_norm:
            return True, "Zona Leste"

    return False, regiao or "Outras regiões"


# ---------------------------------------------------------------------------
# Coletor 1: CGE-SP
# ---------------------------------------------------------------------------

def parse_cge_html(
    html: str,
    cache: dict[str, dict[str, Any]],
    session: requests.Session,
    now_utc: datetime,
) -> tuple[dict[str, Any], bool]:
    soup = BeautifulSoup(html, "html.parser")
    content = soup.select_one(".col-alagamentos .content")
    if content is None:
        raise ValueError("Estrutura esperada '.col-alagamentos .content' não encontrada no HTML do CGE-SP.")

    # Resumo oficial exibido na coluna lateral do CGE
    official_summary = {
        "ativos_transitaveis": 0,
        "ativos_intransitaveis": 0,
        "inativos_transitaveis": 0,
        "inativos_intransitaveis": 0,
    }
    resumo_blocks = soup.select(".alag-resumo")
    for idx, block in enumerate(resumo_blocks[:2]):
        prefix = "ativos" if idx == 0 else "inativos"
        for h1 in block.select("h1"):
            txt = normalize_text(h1.get_text(" ", strip=True))
            m = re.search(r"(\d+)\s*PTS?", txt)
            if not m:
                continue
            val = int(m.group(1))
            if "INTRANSIT" in txt:
                official_summary[f"{prefix}_intransitaveis"] = val
            elif "TRANSIT" in txt:
                official_summary[f"{prefix}_transitaveis"] = val

    # Data exibida no input de busca do CGE
    date_input = soup.select_one("input#campoBusca")
    cge_date = date_input.get("value", "").strip() if date_input else ""

    points: list[dict[str, Any]] = []
    seen_coords: dict[tuple[float, float], int] = {}
    nominatim_budget = {"remaining": MAX_NOMINATIM_PER_RUN, "used": 0}
    cache_dirty = False

    current_region = "São Paulo"
    for elem in content.find_all(["h1", "table"], recursive=False):
        if elem.name == "h1" and "tit-bairros" in (elem.get("class") or []):
            current_region = clean_space(elem.get_text(" ", strip=True))
            continue

        if elem.name == "table" and "tb-pontos-de-alagamentos" in (elem.get("class") or []):
            bairro_td = elem.select_one("td.bairro")
            bairro = clean_space(bairro_td.get_text(" ", strip=True)) if bairro_td else ""

            for bloco in elem.select("div.ponto-de-alagamento"):
                status_li = bloco.find(
                    "li",
                    class_=re.compile(r"^(ativo|inativo)-(transitavel|intransitavel)$"),
                )
                if not status_li:
                    continue
                status_cls = next(
                    c
                    for c in (status_li.get("class") or [])
                    if re.match(r"^(ativo|inativo)-(transitavel|intransitavel)$", c)
                )
                ativo = status_cls.startswith("ativo-")
                transitavel = status_cls.endswith("-transitavel")
                status_label = status_li.get("title") or status_cls.replace("-", " ").title()

                desc_lis = bloco.select("li.arial-descr-alag")
                inicio = ""
                fim = ""
                via = ""
                sentido = ""
                referencia = ""

                if len(desc_lis) >= 1:
                    local_lines = [
                        clean_space(line)
                        for line in desc_lis[0].get_text("\n").splitlines()
                        if clean_space(line)
                    ]
                    if local_lines:
                        m_time = re.search(
                            r"De\s+(\d{2}:\d{2})\s+a(?:\s+(\d{2}:\d{2}))?",
                            local_lines[0],
                            re.I,
                        )
                        if m_time:
                            inicio = m_time.group(1)
                            fim = m_time.group(2) or ""
                    if len(local_lines) >= 2:
                        via = local_lines[1]

                if len(desc_lis) >= 2:
                    det_lines = [
                        clean_space(line)
                        for line in desc_lis[1].get_text("\n").splitlines()
                        if clean_space(line)
                    ]
                    for line in det_lines:
                        if normalize_text(line).startswith("SENTIDO:"):
                            sentido = clean_space(line.split(":", 1)[1])
                        elif normalize_text(line).startswith("REFERENCIA:"):
                            referencia = clean_space(line.split(":", 1)[1])

                corredor_monitorado, corredor_tag = classify_corridor(
                    via, referencia, sentido, bairro, current_region
                )

                lat, lon, precision, dirty = resolve_coordinates(
                    via=via,
                    referencia=referencia,
                    bairro=bairro,
                    regiao=current_region,
                    ativo=ativo,
                    cache=cache,
                    nominatim_budget=nominatim_budget,
                    session=session,
                    now_utc=now_utc,
                )
                if dirty:
                    cache_dirty = True

                point_key = f"{status_cls}|{inicio}|{via}|{referencia}|{sentido}|{bairro}"
                lat, lon = apply_deterministic_jitter(lat, lon, point_key, seen_coords)
                point_id = hashlib.md5(point_key.encode("utf-8")).hexdigest()[:10]

                points.append(
                    {
                        "id": point_id,
                        "ativo": ativo,
                        "transitavel": transitavel,
                        "status": status_cls.replace("-", "_"),
                        "status_label": status_label,
                        "regiao": current_region,
                        "bairro": bairro,
                        "via": via,
                        "sentido": sentido,
                        "referencia": referencia,
                        "inicio": inicio,
                        "fim": fim,
                        "corredor_monitorado": corredor_monitorado,
                        "corredor_tag": corredor_tag,
                        "lat": lat,
                        "lon": lon,
                        "coord_precision": precision,
                    }
                )

    # Ordena: ativos primeiro -> intransitáveis primeiro -> corredores monitorados -> horário mais recente
    points.sort(
        key=lambda p: (
            0 if p["ativo"] else 1,
            0 if not p["transitavel"] else 1,
            0 if p["corredor_monitorado"] else 1,
            p["inicio"] or "00:00",
        )
    )

    ativos = [p for p in points if p["ativo"]]
    inativos = [p for p in points if not p["ativo"]]
    ativos_intrans = [p for p in ativos if not p["transitavel"]]
    ativos_trans = [p for p in ativos if p["transitavel"]]
    monitored_ativos = [p for p in ativos if p["corredor_monitorado"]]
    monitored_intrans = [p for p in monitored_ativos if not p["transitavel"]]
    monitored_trans = [p for p in monitored_ativos if p["transitavel"]]

    empty_notice = "Não há registros de alagamentos" in content.get_text(" ", strip=True)

    return (
        {
            "reference_date": cge_date,
            "empty_day": empty_notice and len(points) == 0,
            "counts": {
                "total_today": len(points),
                "active_total": len(ativos),
                "active_intransitavel": len(ativos_intrans),
                "active_transitavel": len(ativos_trans),
                "inactive_total": len(inativos),
                "monitored_active_total": len(monitored_ativos),
                "monitored_active_intransitavel": len(monitored_intrans),
                "monitored_active_transitavel": len(monitored_trans),
            },
            "official_summary": official_summary,
            "points": points,
        },
        cache_dirty,
    )


def fetch_cge(
    session: requests.Session, cache: dict[str, dict[str, Any]], now_utc: datetime
) -> tuple[dict[str, Any], bool]:
    resp = session.get(CGE_URL, headers=HTTP_HEADERS, timeout=20)
    resp.raise_for_status()
    resp.encoding = resp.encoding or "utf-8"
    return parse_cge_html(resp.text, cache, session, now_utc)


# ---------------------------------------------------------------------------
# Coletor 2: Open-Meteo (chuva em 4 pontos-chave da bacia)
# ---------------------------------------------------------------------------

def fetch_open_meteo(session: requests.Session) -> list[dict[str, Any]]:
    lats = ",".join(str(st["lat"]) for st in RAIN_STATIONS)
    lons = ",".join(str(st["lon"]) for st in RAIN_STATIONS)
    params = {
        "latitude": lats,
        "longitude": lons,
        "current": "precipitation,rain,weather_code,temperature_2m",
        "hourly": "precipitation,rain",
        "past_hours": 4,
        "forecast_hours": 1,
        "timezone": "America/Sao_Paulo",
    }
    resp = session.get(OPEN_METEO_URL, params=params, headers=HTTP_HEADERS, timeout=15)
    resp.raise_for_status()
    payload = resp.json()
    if isinstance(payload, dict):
        payload = [payload]

    readings: list[dict[str, Any]] = []
    for station, item in zip(RAIN_STATIONS, payload):
        current = item.get("current") or {}
        hourly = item.get("hourly") or {}
        hourly_precip = [
            float(v) if v is not None else 0.0
            for v in (hourly.get("precipitation") or [])
        ]
        hourly_times = hourly.get("time") or []

        precip_atual_15m = round(float(current.get("precipitation") or 0.0), 2)
        chuva_1h = round(hourly_precip[-1], 2) if hourly_precip else 0.0
        chuva_3h = (
            round(sum(hourly_precip[-3:]), 2) if len(hourly_precip) >= 1 else 0.0
        )

        wmo_code = int(current.get("weather_code") or 0)
        wmo_label, wmo_icon = WMO_CODES.get(wmo_code, ("Tempo variável", "cloudy"))

        # Classificação local de intensidade
        if chuva_1h >= 10.0 or chuva_3h >= 20.0:
            intensity = "forte"
        elif chuva_1h >= 5.0:
            intensity = "moderada"
        elif chuva_1h >= 0.5 or precip_atual_15m >= 0.2:
            intensity = "fraca"
        else:
            intensity = "sem_chuva"

        readings.append(
            {
                "id": station["id"],
                "name": station["name"],
                "short_name": station["short_name"],
                "lat": station["lat"],
                "lon": station["lon"],
                "observed_at": current.get("time") or "",
                "temperature_c": round(float(current.get("temperature_2m") or 0.0), 1),
                "precip_current_15m_mm": precip_atual_15m,
                "rain_1h_mm": chuva_1h,
                "rain_3h_mm": chuva_3h,
                "intensity": intensity,
                "weather_code": wmo_code,
                "weather_label": wmo_label,
                "weather_icon": wmo_icon,
                "hourly_series": [
                    {"time": t[-5:], "mm": round(mm, 2)}
                    for t, mm in zip(hourly_times[-4:], hourly_precip[-4:])
                ],
            }
        )
    return readings


# ---------------------------------------------------------------------------
# Coletor 3: SAISP / FCTH (avisos hidrológicos públicos de rios)
# ---------------------------------------------------------------------------

def fetch_saisp_alerts(
    session: requests.Session, now_brt: datetime
) -> dict[str, Any]:
    resp = session.get(SAISP_AVISOS_URL, headers=HTTP_HEADERS, timeout=15)
    resp.raise_for_status()
    resp.encoding = resp.encoding or "utf-8"
    soup = BeautifulSoup(resp.text, "html.parser")

    cutoff = now_brt - timedelta(hours=18)
    latest_by_station: dict[str, dict[str, Any]] = {}

    for th in soup.select("th.data"):
        header_txt = clean_space(th.get_text(" ", strip=True))
        # Exemplo real: "2026-12-16 20:45:58.445931- AT-JACU.PANTANAL"
        m = re.match(
            r"^(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})(?:\.\d+)?\s*-\s*([A-Z]{2})-(.+)$",
            header_txt,
        )
        if not m:
            continue

        ts_str, prefix, station_code = m.group(1), m.group(2), clean_space(m.group(3))
        try:
            dt = datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BRT_TZ)
        except ValueError:
            continue

        if dt < cutoff:
            continue

        tr = th.find_parent("tr")
        next_tr = tr.find_next_sibling("tr") if tr else None
        pre = next_tr.find("pre") if next_tr else None
        message = clean_space(pre.get_text(" ", strip=True)) if pre else ""

        # Como o HTML vem do mais recente para o mais antigo, mantemos a primeira ocorrência
        if station_code in latest_by_station:
            continue

        level_name, severity = SAISP_LEVEL_MAP.get(prefix, ("INFO", 0))
        norm_combined = normalize_text(f"{station_code} {message}")
        is_main_basin = any(kw in norm_combined for kw in SAISP_MAIN_RIVER_KEYWORDS)

        # Extrai nome legível do rio/posto antes de "passou" ou "recuou"
        station_name = re.split(
            r"\s+(?:passou|recuou|entrou|retornou|permanece)\b",
            message,
            maxsplit=1,
            flags=re.I,
        )[0].strip(" -/")

        latest_by_station[station_code] = {
            "station_code": station_code,
            "station_name": station_name or station_code,
            "level": level_name,
            "severity": severity,
            "main_basin_river": is_main_basin,
            "time_brt": dt.strftime("%d/%m %H:%M"),
            "timestamp_iso": dt.isoformat(),
            "message": message,
        }

    all_recent = list(latest_by_station.values())
    active_alerts = [a for a in all_recent if a["severity"] >= 1]
    active_alerts.sort(
        key=lambda a: (
            -a["severity"],
            0 if a["main_basin_river"] else 1,
            a["timestamp_iso"],
        )
    )
    # Reordena empatados por mais recente primeiro
    active_alerts.sort(
        key=lambda a: (
            a["severity"],
            1 if a["main_basin_river"] else 0,
            a["timestamp_iso"],
        ),
        reverse=True,
    )

    main_river_critical = [
        a
        for a in active_alerts
        if a["main_basin_river"] and a["level"] in ("ALERTA", "EMERGENCIA")
    ]
    normal_count = sum(1 for a in all_recent if a["level"] == "NORMAL")

    return {
        "window_hours": 18,
        "active_alerts": active_alerts,
        "main_river_critical_count": len(main_river_critical),
        "returned_to_normal_count": normal_count,
    }


# ---------------------------------------------------------------------------
# Coletor 4: RainViewer (metadados do radar de chuva)
# ---------------------------------------------------------------------------

def fetch_rainviewer(session: requests.Session) -> dict[str, Any]:
    resp = session.get(RAINVIEWER_URL, headers=HTTP_HEADERS, timeout=15)
    resp.raise_for_status()
    data = resp.json()
    host = data.get("host", "https://tilecache.rainviewer.com")
    past = (data.get("radar") or {}).get("past") or []
    recent = past[-6:]

    frames: list[dict[str, Any]] = []
    for frame in recent:
        ts = int(frame["time"])
        path = frame["path"]
        dt_brt = datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(BRT_TZ)
        frames.append(
            {
                "time": ts,
                "time_brt": dt_brt.strftime("%H:%M"),
                "path": path,
                "tile_url": f"{host}{path}/256/{{z}}/{{x}}/{{y}}/2/1_1.png",
            }
        )

    latest = frames[-1] if frames else None
    return {
        "host": host,
        "generated": data.get("generated"),
        "max_native_zoom": 7,
        "color_scheme": 2,
        "latest_frame": latest,
        "frames": frames,
    }


# ---------------------------------------------------------------------------
# Índice Heurístico de Risco (Verde / Amarelo / Vermelho)
# ---------------------------------------------------------------------------

def compute_risk(
    cge_data: dict[str, Any] | None,
    rain_data: list[dict[str, Any]],
    saisp_data: dict[str, Any] | None,
) -> dict[str, Any]:
    counts = (cge_data or {}).get("counts") or {}
    monitored_intrans = int(counts.get("monitored_active_intransitavel") or 0)
    total_intrans = int(counts.get("active_intransitavel") or 0)
    other_intrans = max(0, total_intrans - monitored_intrans)
    total_trans = int(counts.get("active_transitavel") or 0)
    monitored_trans = int(counts.get("monitored_active_transitavel") or 0)

    max_rain_1h = 0.0
    max_rain_1h_region = ""
    max_rain_3h = 0.0
    max_rain_3h_region = ""
    for r in rain_data:
        if r["rain_1h_mm"] >= max_rain_1h:
            max_rain_1h = r["rain_1h_mm"]
            max_rain_1h_region = r["short_name"]
        if r["rain_3h_mm"] >= max_rain_3h:
            max_rain_3h = r["rain_3h_mm"]
            max_rain_3h_region = r["short_name"]

    saisp_critical = [
        a
        for a in ((saisp_data or {}).get("active_alerts") or [])
        if a.get("main_basin_river") and a.get("level") in ("ALERTA", "EMERGENCIA")
    ]

    reasons: list[str] = []

    # Regra VERMELHO (Alerta): ponto(s) intransitável(is) ativo(s) nas Marginais / corredores monitorados
    if monitored_intrans > 0:
        corridors = sorted(
            {
                p["corredor_tag"]
                for p in (cge_data or {}).get("points", [])
                if p["ativo"] and not p["transitavel"] and p["corredor_monitorado"]
            }
        )
        corridors_txt = ", ".join(corridors) if corridors else "corredores monitorados"
        plural = "ponto intransitável ativo" if monitored_intrans == 1 else "pontos intransitáveis ativos"
        reasons.append(f"{monitored_intrans} {plural} no CGE ({corridors_txt})")
        if other_intrans > 0:
            reasons.append(f"+{other_intrans} intransitável(is) em outras regiões de SP")
        if total_trans > 0:
            reasons.append(f"{total_trans} ponto(s) transitável(is) ativo(s)")
        if saisp_critical:
            reasons.append(
                f"{len(saisp_critical)} rio(s) principal(is) em {saisp_critical[0]['level']} no SAISP"
            )
        if max_rain_1h >= 10.0:
            reasons.append(f"chuva forte ({max_rain_1h:.1f} mm/h em {max_rain_1h_region})")
        elif max_rain_1h >= 5.0:
            reasons.append(f"chuva moderada ({max_rain_1h:.1f} mm/h em {max_rain_1h_region})")

        return {
            "level": "vermelho",
            "label": "Alerta",
            "summary": "; ".join(reasons[:3]) + ".",
            "reasons": reasons,
            "metrics": {
                "max_rain_1h_mm": max_rain_1h,
                "max_rain_1h_region": max_rain_1h_region,
                "max_rain_3h_mm": max_rain_3h,
                "max_rain_3h_region": max_rain_3h_region,
                "saisp_main_river_alerts": len(saisp_critical),
            },
        }

    # Regra AMARELO (Atenção)
    if other_intrans > 0:
        reasons.append(
            f"{other_intrans} ponto(s) intransitável(is) ativo(s) fora dos corredores monitorados"
        )
    if total_trans > 0:
        if monitored_trans > 0:
            reasons.append(
                f"{total_trans} ponto(s) transitável(is) ativo(s) no CGE ({monitored_trans} em área monitorada)"
            )
        else:
            reasons.append(f"{total_trans} ponto(s) transitável(is) ativo(s) no CGE")

    if max_rain_1h >= 10.0:
        reasons.append(f"chuva forte ({max_rain_1h:.1f} mm/h em {max_rain_1h_region})")
    elif max_rain_1h >= 5.0:
        reasons.append(f"chuva moderada ({max_rain_1h:.1f} mm/h em {max_rain_1h_region})")

    if max_rain_3h >= 20.0:
        reasons.append(
            f"acumulado elevado nas últimas 3h ({max_rain_3h:.1f} mm em {max_rain_3h_region})"
        )

    if saisp_critical:
        river_names = ", ".join(a["station_name"] for a in saisp_critical[:2])
        suffix = f" (+{len(saisp_critical) - 2})" if len(saisp_critical) > 2 else ""
        reasons.append(f"SAISP em ALERTA/EMERGÊNCIA: {river_names}{suffix}")

    if reasons:
        return {
            "level": "amarelo",
            "label": "Atenção",
            "summary": "; ".join(reasons[:3]) + ".",
            "reasons": reasons,
            "metrics": {
                "max_rain_1h_mm": max_rain_1h,
                "max_rain_1h_region": max_rain_1h_region,
                "max_rain_3h_mm": max_rain_3h,
                "max_rain_3h_region": max_rain_3h_region,
                "saisp_main_river_alerts": len(saisp_critical),
            },
        }

    # Regra VERDE (Normal)
    rain_desc = (
        f"chuva fraca (máx. {max_rain_1h:.1f} mm/h em {max_rain_1h_region})"
        if max_rain_1h > 0
        else "sem chuva significativa na bacia"
    )
    return {
        "level": "verde",
        "label": "Normal",
        "summary": f"Sem pontos ativos no CGE nas áreas monitoradas, rios principais normais e {rain_desc}.",
        "reasons": [
            "0 pontos ativos no CGE nas áreas monitoradas",
            rain_desc,
            "Rios principais da bacia sem alerta no SAISP",
        ],
        "metrics": {
            "max_rain_1h_mm": max_rain_1h,
            "max_rain_1h_region": max_rain_1h_region,
            "max_rain_3h_mm": max_rain_3h,
            "max_rain_3h_region": max_rain_3h_region,
            "saisp_main_river_alerts": 0,
        },
    }


# ---------------------------------------------------------------------------
# Execução principal
# ---------------------------------------------------------------------------

def main() -> None:
    now_utc, now_brt = now_timestamps()
    session = requests.Session()
    geocode_cache = load_geocode_cache()
    cache_dirty = False

    source_status: dict[str, dict[str, Any]] = {}

    # 1. CGE-SP
    cge_data: dict[str, Any] = {
        "reference_date": "",
        "empty_day": False,
        "counts": {
            "total_today": 0,
            "active_total": 0,
            "active_intransitavel": 0,
            "active_transitavel": 0,
            "inactive_total": 0,
            "monitored_active_total": 0,
            "monitored_active_intransitavel": 0,
            "monitored_active_transitavel": 0,
        },
        "official_summary": {},
        "points": [],
    }
    try:
        cge_data, cache_dirty = fetch_cge(session, geocode_cache, now_utc)
        source_status["cge_sp"] = {
            "ok": True,
            "url": CGE_URL,
            "checked_at_utc": now_utc.isoformat(),
            "note": f"{cge_data['counts']['active_total']} ativo(s), {cge_data['counts']['total_today']} registro(s) hoje",
        }
    except Exception as exc:
        source_status["cge_sp"] = {
            "ok": False,
            "url": CGE_URL,
            "checked_at_utc": now_utc.isoformat(),
            "error": str(exc),
        }

    # 2. Open-Meteo
    rain_data: list[dict[str, Any]] = []
    try:
        rain_data = fetch_open_meteo(session)
        source_status["open_meteo"] = {
            "ok": True,
            "url": OPEN_METEO_URL,
            "checked_at_utc": now_utc.isoformat(),
            "note": f"{len(rain_data)} regiões coletadas (fonte primária de chuva)",
        }
    except Exception as exc:
        source_status["open_meteo"] = {
            "ok": False,
            "url": OPEN_METEO_URL,
            "checked_at_utc": now_utc.isoformat(),
            "error": str(exc),
        }

    # 3. SAISP / FCTH (avisos públicos de rios)
    saisp_data: dict[str, Any] = {
        "window_hours": 18,
        "active_alerts": [],
        "main_river_critical_count": 0,
        "returned_to_normal_count": 0,
    }
    try:
        saisp_data = fetch_saisp_alerts(session, now_brt)
        source_status["saisp"] = {
            "ok": True,
            "url": SAISP_AVISOS_URL,
            "checked_at_utc": now_utc.isoformat(),
            "note": (
                f"{len(saisp_data['active_alerts'])} aviso(s) hidrológico(s) ativo(s) via avisos.jsp "
                "(telemetria /geral/processo.jsp exige login HTTP 401)"
            ),
        }
    except Exception as exc:
        source_status["saisp"] = {
            "ok": False,
            "url": SAISP_AVISOS_URL,
            "checked_at_utc": now_utc.isoformat(),
            "error": str(exc),
            "note": "Telemetria /geral/processo.jsp exige login (401); falha ao consultar avisos.jsp.",
        }

    # 4. RainViewer
    radar_data: dict[str, Any] = {
        "host": "https://tilecache.rainviewer.com",
        "generated": None,
        "max_native_zoom": 7,
        "color_scheme": 2,
        "latest_frame": None,
        "frames": [],
    }
    try:
        radar_data = fetch_rainviewer(session)
        source_status["rainviewer"] = {
            "ok": True,
            "url": RAINVIEWER_URL,
            "checked_at_utc": now_utc.isoformat(),
            "note": f"{len(radar_data['frames'])} frame(s) de radar disponíveis (maxNativeZoom=7)",
        }
    except Exception as exc:
        source_status["rainviewer"] = {
            "ok": False,
            "url": RAINVIEWER_URL,
            "checked_at_utc": now_utc.isoformat(),
            "error": str(exc),
        }

    # 5. Índice Heurístico de Risco
    risk = compute_risk(cge_data, rain_data, saisp_data)

    payload = {
        "schema_version": 1,
        "generated_at_utc": now_utc.isoformat(),
        "generated_at_brt": now_brt.strftime("%d/%m/%Y %H:%M"),
        "generated_at_brt_iso": now_brt.isoformat(),
        "risk": risk,
        "cge": cge_data,
        "rain": rain_data,
        "saisp": saisp_data,
        "radar": radar_data,
        "source_status": source_status,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = OUTPUT_PATH.with_suffix(".json.tmp")
    tmp_out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_out, OUTPUT_PATH)

    if cache_dirty:
        save_geocode_cache(geocode_cache)

    print(
        f"[OK] {OUTPUT_PATH.relative_to(ROOT_DIR)} atualizado | "
        f"Risco: {risk['level'].upper()} ({risk['label']}) | "
        f"CGE ativos: {cge_data['counts']['active_total']} "
        f"(intransitáveis monitorados: {cge_data['counts']['monitored_active_intransitavel']}) | "
        f"SAISP ativos: {len(saisp_data['active_alerts'])}"
    )


if __name__ == "__main__":
    main()
