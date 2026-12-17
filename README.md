# Monitor de Alagamentos SP (Tempo Real)

Painel público, gratuito e mobile-first para acompanhar alagamentos e chuvas em tempo real na Região Metropolitana de São Paulo, com foco nas **Marginais Tietê e Pinheiros**, **Zona Leste** e **eixo Guarulhos–SP**.

🔗 **Acesse o painel ao vivo:** [https://ruizjgg.github.io/Radar-Alagamento-SP/](https://ruizjgg.github.io/Radar-Alagamento-SP/)

Funciona de graça com **GitHub Pages** (`/docs`) + **GitHub Actions** (atualização automática a cada ~15 minutos).

## Fontes de dados (sem chave de API)

1. **CGE-SP (Prefeitura de São Paulo):** [`cgesp.org/v3/alagamentos.jsp`](https://www.cgesp.org/v3/alagamentos.jsp) — pontos de alagamento ativos e inativos (transitáveis e intransitáveis).
2. **Open-Meteo API:** [`api.open-meteo.com`](https://open-meteo.com/) — precipitação atual, última 1h e acumulado de 3h em 4 pontos-chave da bacia (Guarulhos, Marginal Tietê/Ponte das Bandeiras, Marginal Pinheiros/Faria Lima e Zona Leste).
3. **SAISP / FCTH:** [`saisp.br/geral/avisos.jsp`](https://www.saisp.br/geral/avisos.jsp) — avisos hidrológicos públicos de rios e córregos da bacia do Alto Tietê. *(Nota: a telemetria numérica `/geral/processo.jsp` exige autenticação HTTP 401; por isso a Open-Meteo é usada como fonte primária de chuva e os avisos públicos do SAISP entram como camada hidrológica complementar.)*
4. **RainViewer API:** [`api.rainviewer.com/public/weather-maps.json`](https://api.rainviewer.com/public/weather-maps.json) — camada de radar meteorológico de chuva sobreposta no mapa Leaflet (`maxNativeZoom: 7`).

## Índice Heurístico de Risco

- **Verde (Normal):** 0 pontos ativos nas áreas monitoradas, sem intransitáveis em SP, chuva fraca/zero (`< 5 mm/h` e `< 20 mm/3h`) e rios principais sem alerta.
- **Amarelo (Atenção):** sem ponto intransitável nos corredores monitorados, mas com chuva moderada (`5–9,9 mm/h`), chuva forte (`>= 10 mm/h` ou `>= 20 mm/3h`), pontos transitáveis ativos, ponto intransitável fora dos corredores monitorados ou rios principais da bacia (Tietê/Penha, Pinheiros, Tamanduateí, Aricanduva) em `ALERTA`/`EMERGENCIA` no SAISP.
- **Vermelho (Alerta):** 1 ou mais pontos **intransitáveis ativos** no CGE nas Marginais Tietê/Pinheiros, Zona Leste ou eixo Guarulhos–SP.

## Como rodar localmente

```bash
python -m venv .venv
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
# source .venv/bin/activate

pip install -r requirements.txt
python scripts/update_data.py
python -m http.server -d docs 8000
```

Acesse `http://localhost:8000` no navegador.

## Como publicar grátis no GitHub Pages

1. Faça push deste repositório para o GitHub (repositório público para GitHub Pages + Actions gratuitos sem restrição).
2. Em **Settings → Pages**:
   - **Source:** `Deploy from a branch`
   - **Branch:** `main` e pasta `/docs` → clique em **Save**.
3. Em **Settings → Actions → General → Workflow permissions**:
   - Marque **Read and write permissions** → clique em **Save**.
4. Em **Actions → Atualizar Monitor de Alagamentos SP**, clique em **Run workflow** para executar a primeira coleta imediatamente (depois ela roda automaticamente a cada ~15 minutos).

## Desenvolvimento com IA

Este projeto foi desenvolvido com auxílio de inteligência artificial usando **Google Antigravity** (planejamento, inspeção das respostas HTTP das fontes, geração e teste local do código) e **Gemini** (definição da arquitetura, regras de negócio, publicação no GitHub Pages e ajuste do workflow do GitHub Actions com `git clone` direto para compatibilidade com repositórios `sha256`).

> **Aviso:** Este painel consolida dados públicos em caráter informativo e heurístico, e o agendamento gratuito do GitHub Actions geralmente sofre atrasos de alguns minutos em horários de pico. Em emergências, consulte os canais oficiais (Defesa Civil `199`, CET `156`, CGE-SP e SAISP).
