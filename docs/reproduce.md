# 复现说明（reproduce）

## 1. 离线判定层（无需任何外部密钥）

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
sh scripts/test.sh
```

`scripts/test.sh` 依次：
1. `scripts/pg_start.sh`：复制一份以 `--auth-host=scram-sha-256` 初始化的 PostgreSQL **16.4** 集群到 `.pgdata/`，在 `127.0.0.1:55889` 启动，`pg_hba` 全部 scram，建库 `qa_2589`，并打印 `select version()`。
2. `ruff check --force-exclude app tests tools`
3. `mypy app tests`
4. `alembic upgrade head` → `alembic downgrade base` → `alembic upgrade head` → `alembic check`（期望 `No new upgrade operations detected.`）
5. `pytest -q`（默认 `PIC_TEST_DSN` 指向上述实例，fixture 再从迁移重建一次 schema）

结束由 trap 调用 `scripts/pg_stop.sh` 停库。判定只看这三步的退出码与输出，原文保存在 `docs/test-results.txt`。

没有 PostgreSQL 16.4 环境时，用任意 16.x 实例并显式给出 DSN，效果等价：

```sh
export PIC_TEST_DSN='postgresql+psycopg://postgres:maplesecret@127.0.0.1:5432/qa_2589'
python3 -m alembic upgrade head && python3 -m alembic check
python3 -m ruff check app tests tools && python3 -m mypy app tests && python3 -m pytest -q
```

CI（GitHub Actions）用 `postgres:16.4` service 容器跑同一组命令，环境变量相同（端口 5432）。

## 2. 离线模型路径（默认）

`app/minutes.py::extract_chunk` 是确定性关键词抽取器：同一输入每次得到同一输出，不访问网络、不读模型权重。切块（`chunk_turns`）、合并去重（`merge_chunks`）、evidence 编号回写、版本逻辑都不依赖模型，因此模型路径可单独替换。

HTTP 层验证：`tests/test_minutes.py` 全部通过 FastAPI `TestClient` 走真实 ASGI 请求（`POST/GET/PUT`），不是纯函数调用；`tests/test_privacy.py` 静态断言应用代码不含网络库导入。

## 3. 真实模型路径（接入 S5-GW）

保持输出 Schema 不变，把 `extract_chunk(turns, chunk_index, chunk_total)` 改为调用 S5-GW：

- 输入：该块的 `Turn(seq, speaker, text)` 列表 + 固定的 JSON Schema 提示词。
- 输出：`{"summary", "needs", "decision_makers", "next_steps", "evidence_within_original"}`；`evidence_seqs` 必须是该块内出现过的原始 `seq`。
- 失败重试 2 次后仍不合法，则把任务标为 `failed` 并返回 503，不写入版本。
- `merge_chunks` 不变：仍需按三类键去重并取 evidence 并集。

接入后判定层命令不变；离线测试用 `SAI_MINUTES_MODEL=stub`（默认）保证 CI 不依赖网关。

## 4. 常用环境变量

| 变量 | 默认 | 含义 |
| --- | --- | --- |
| `PIC_TEST_DSN` | `postgresql+psycopg://postgres:maplesecret@127.0.0.1:55889/qa_2589` | 测试/运行数据库 |
| `SAI_MINUTES_CHUNK_CHARS` | `6000` | 每块字数上限（非法值回退 6000） |
| `PG_PORT` / `PG_DB` / `PG_BASE` | `55889` / `qa_2589` / `.pgdata` | 本地脚本实例参数 |
