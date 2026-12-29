# Crawler AI

[English](README.md) | **繁體中文**

Crawler AI 將 RSS 與網頁文章擷取成可搜尋的資料集。示範以一份虛構的社區電子報為例，
從 RSS 收錄一篇文章，從網頁擷取另一篇文章，並追蹤轉載內容和一則字數較少的公告。

> [**線上示範（Streamlit Community Cloud）**](https://crawler-ai-pipeline-le3mgc95j6x5scqcfnuqux.streamlit.app/)
>
> 線上版使用離線合成快照。你可以切換四個頁籤，並以正規化網址、canonical 網址或
> 內容指紋查詢重複文章。若想在本機實際執行 Crawl4AI、Redis 和 PostgreSQL，
> 請依下方的 Docker Compose 步驟操作。

## 擷取流程儀表板

在 Streamlit 儀表板查看執行概況、去重與品質稽核、文章內容及來源登錄。
連接即時 API 後，也能在儀表板將兩份合成 feed 加入擷取佇列。
即時資料查詢與擷取操作皆透過 FastAPI。

![執行概況顯示保存、重複和失敗的計數及堆疊長條圖](docs/screenshots/dashboard-overview.png)

<details>
<summary>去重稽核與文章瀏覽</summary>

![去重稽核顯示各網址的比對結果，以及互動查詢表單](docs/screenshots/dashboard-dedupe-audit.png)

![文章瀏覽顯示一篇未產生內容指紋的低品質公告](docs/screenshots/dashboard-article-explorer.png)

</details>

### 在本機開啟離線快照

從專案根目錄建立 Python 3.12 以上的虛擬環境，再安裝儀表板所需套件。
將 `CRAWLER_API_URL` 保持未設定，儀表板就會載入隨附的[合成快照](demo/snapshot.json)。

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r dashboard/requirements.txt
streamlit run dashboard/app.py
```

開啟 `http://localhost:8501`。可依條件篩選執行紀錄與文章，並使用三種去重查詢。
離線版與 API 共用同一套網址正規化規則。Streamlit Community Cloud 的入口是
`dashboard/app.py`，所需套件列在同一個目錄。

## 用 Docker Compose 實跑

先安裝 Docker Compose v2 與 Python 3。首次執行需要網路來下載容器映像、套件及
Chromium。在專案根目錄用 Bash 或 Zsh 執行下列指令。

```sh
export API_TOKENS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export API_PORT=8765
export DASHBOARD_PORT=8501
docker compose -p crawler-ai-demo up --build --wait
python3 demo/smoke.py --api "http://127.0.0.1:$API_PORT"
```

開啟 `http://127.0.0.1:8501` 查看即時儀表板。如果連接埠已被占用，可調整
`API_PORT` 或 `DASHBOARD_PORT`。Compose 會將 API 的 Bearer token 提供給 Streamlit。
若另外啟動 Streamlit，可設定 `CRAWLER_API_URL` 和 `CRAWLER_API_TOKEN`，也可用
`API_TOKENS` 提供 token。Compose 也可從本機的 `.env` 讀取設定，格式請參考
[環境變數範例](.env.example)。

API 需要 Bearer token，且只開放給本機連線。PostgreSQL、Redis 和
[合成範例網站](demo/fixtures/) 位於這個 Compose 專案的內部網路。
[來源設定](sources.yml) 指向合成網站，示範環境只接受該網站作為擷取目標。

`demo/smoke.py` 預期從空的示範資料庫開始。它會驗證受保護的端點需要驗證，
透過 `POST /runs` 啟動擷取、輪詢 `GET /runs/{id}` 等待完成，再用文章搜尋、去重查詢
和文章詳情確認結果。使用預設連接埠時，可在 `http://127.0.0.1:8765/docs` 開啟
OpenAPI 介面，點選 **Authorize** 輸入 Bearer token。

| 輸入 | 已保存 | 重複 | 失敗 |
| --- | ---: | ---: | ---: |
| `feed.xml` | 3 | 2 | 0 |
| `replay.xml` | 0 | 1 | 0 |

第一輪保存兩篇完整文章和一則標為 `low_quality` 的短公告。RSS 的轉載使用不同網址，
但內文相同。另一份 HTML 頁面使用不同內文，但標示相同 canonical 網址。第二輪用不同的
追蹤參數送入原本的 RSS 文章，經過正規化後比對到已保存的網址。短公告可搜尋，
但不會產生內容指紋。`success_count` 計算保存成功的筆數，包含低品質公告。

### 查詢執行與稽核紀錄

下列唯讀 API 都需要 Bearer token，也是儀表板讀取執行紀錄的來源。

| 端點 | 回傳資料 |
| --- | --- |
| `GET /runs` | 執行紀錄，從新到舊排列。支援 `limit`（1–100，預設 20）、`offset`、`status` 和 `source_id`。 |
| `GET /runs/{run_id}/attempts` | 依時間排列的擷取紀錄。若有關聯文章，會附上文章網址、canonical 網址、是否有內容指紋及擷取來源。 |

若要重建離線快照，先在全新的合成資料庫執行 smoke test。安裝儀表板套件後，在 API
仍執行且環境變數仍有 token 的情況下匯出快照。

```sh
python3 -m demo.export_snapshot --api "http://127.0.0.1:$API_PORT"
```

也可以在 PostgreSQL 查看每個網址的比對結果。canonical 網址和內容指紋命中時，
稽核紀錄都會標為 `duplicate_content`，關聯的文章 ID 可用來查到命中的紀錄。

```sh
docker compose -p crawler-ai-demo exec -T db psql -U crawler -d crawler_ai_demo <<'SQL'
SELECT ca.status AS attempt, a.status AS article,
       ca.normalized_url AS incoming_url, a.normalized_url AS matched_url
FROM crawl_attempts AS ca
JOIN articles AS a ON ca.article_id = a.id
ORDER BY ca.started_at;
SQL
```

完成後可移除示範用容器、網路與資料庫 volume。下次啟動時會重新建立空資料庫。

```sh
docker compose -p crawler-ai-demo down --volumes
```

## 擷取、去重與品質分流

1. [FastAPI](crawler_ai/api/runs.py) 先在 PostgreSQL 建立待執行紀錄，再將 arq 工作
   排入 Redis。[worker](crawler_ai/worker.py) 更新狀態並呼叫
   [來源執行流程](crawler_ai/services/runner.py)。
2. [探索流程](crawler_ai/services/discovery.py) 優先讀 RSS 或 Atom，也能從列表頁取得
   文章連結。[擷取流程](crawler_ai/services/pipeline.py) 直接採用有完整內文的 feed。
   只有摘要時，交給 Crawl4AI 搭配無頭 Chromium 擷取網頁。兩種方式共用文章模型和
   擷取稽核。
3. 擷取網頁前，先移除追蹤參數並以正規化網址去重。取得內文後，再比對 canonical
   網址和 SHA-256 內容指紋。計算指紋前會統一空白字元與字母大小寫。
   [PostgreSQL 的唯一性限制](alembic/versions/0001_initial_schema.py) 可防止並行請求
   重複寫入。品質規則會標記內容過短等情況，並略過低品質內容或驗證頁的指紋，
   避免不同網址的樣板內容互相誤判為重複。
4. [文章搜尋](crawler_ai/api/articles.py) 可依來源、狀態和關鍵字篩選，也可回傳摘要。
   去重查詢支援三種鍵。執行計數器會彙整保存、重複及失敗筆數，而 `crawl_attempts`
   會留下各網址命中的文章紀錄。

優先使用 feed 提供的內文可以減少瀏覽器擷取。內容指紋用於精確比對，
改寫過的摘要或相似文章仍可能分開保存。品質門檻是經驗規則。
示範中的 Redis 資料不會持久化，建立資料庫紀錄與排入佇列是兩個獨立操作。
請以可信任的本機輸入和可重建的資料庫執行這套示範。

## 執行測試

測試會建置含開發工具的映像，並使用獨立的 Compose 專案。PostgreSQL 只在該專案
的內部網路監聽。整合測試會建立並重設 `crawler_ai_test`，且只接受使用此資料庫
名稱的連線設定。

```sh
docker compose -p crawler-ai-check run --build --rm test
docker compose -p crawler-ai-check down --volumes
```

上列指令執行 Ruff 靜態與格式檢查、isort 和 pytest。另可透過實跑示範驗證
Alembic migrations，以及 Redis、worker 和 Chromium 的整合流程。

## 授權

本專案採用 [MIT License](LICENSE)。

[合成範例](demo/fixtures/)與[快照](demo/snapshot.json)的文章內容皆為本專案撰寫的虛構
社區電子報內容。
