# SAI-027 拜访纪要生成与版本保存

会员空间平台「招商 AI」模块的拜访纪要接口 PoC：来源二选一（转写录音 / 手写要点）、长转写按说话人轮次切块并重叠、块级抽取后合并去重、只追加的版本历史与人工编辑版本。

- 后端：Python 3.12 + FastAPI + SQLAlchemy 2 + Alembic + PostgreSQL 16.4（TCP + SCRAM-SHA-256）
- 识别引擎：本 PoC 用**离线确定性抽取器**（关键词）代替模型网关 S5-GW；输出 Schema 与真实模型一致，替换点见下文
- 所有数据为虚构样例，仓库不含真实个人信息、企业信息或凭据

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/sai/visits/{visit_id}/minutes` | 生成纪要：`{"recording_id": "..."}` 或 `{"notes_text": "..."}`，入队 `visit_minutes` 任务并返回 `task_id`（202） |
| GET | `/api/sai/visits/{visit_id}/minutes/latest` | 最新版本的结构化纪要、`source`、`review_status`；`?version=N` 查历史版本 |
| PUT | `/api/sai/visits/{visit_id}/minutes/{task_id}` | 保存人工编辑，追加 `source=human_edit` 的新版本（版本号 +1），历史全部保留 |

### 请求/响应示例

```sh
BASE=http://127.0.0.1:8000
curl -s -X POST $BASE/api/sai/visits/visit-1/minutes \
  -H 'Content-Type: application/json' -H 'X-User-Id: u-sales' \
  -d '{"notes_text":"客户需要四十个工位，下周三之前给出正式方案与报价。采购负责人王经理负责对接。"}'
# {"task_id":"...","status":"done","version":1,"source":"notes","reused":false}

curl -s "$BASE/api/sai/visits/visit-1/minutes/latest"
# {"task_id":"...","version":1,"source":"ai_generated","review_status":"pending_review",
#  "content":{"summary":"共 1 个处理块，合并后 1 项需求、1 项待办、1 位决策人。",
#             "needs":[{"need_type":"workstation","description":"客户提到工位需求","evidence_seqs":[0]}],
#             "decision_makers":[...],"next_steps":[...],"evidence_within_original":true}}

curl -s -X PUT $BASE/api/sai/visits/visit-1/minutes/<task_id> \
  -H 'Content-Type: application/json' -d '{"content":{"summary":"人工修订版"}}'
# {"task_id":"...","version":2,"source":"human_edit"}

curl -s "$BASE/api/sai/visits/visit-1/minutes/latest?version=1"   # 旧版本仍可查
```

### 错误契约

| 场景 | 状态码 | `detail.code` |
| --- | --- | --- |
| `notes_text` 少于 20 字或超过 5000 字（或全空白） | 422 | `NOTES_LENGTH` |
| `notes_text` 解析后没有任何要点（如只有标点） | 422 | `NOTES_EMPTY` |
| 同时给两个来源 / 一个都不给 | 422 | `ONE_SOURCE_REQUIRED` |
| 拜访已撤回录音同意 | 410 | `RECORDING_CONSENT_REVOKED` |
| 录音不存在或不属于该拜访 | 404 | `RECORDING_NOT_FOUND` |
| 转写未完成 | 409 | `TRANSCRIPT_NOT_READY` |
| 告知校验未通过 | 409 | `CONSENT_NOT_ACKNOWLEDGED` |
| 转写没有分段 | 409 | `TRANSCRIPT_EMPTY` |
| 拜访不存在 / 已软删除 / 跨组织访问 | 404 | `VISIT_NOT_FOUND` |
| 任务不存在或不属于该拜访 | 404 | `TASK_NOT_FOUND` |
| 编辑内容为空 | 422 | `CONTENT_REQUIRED` |
| 版本号不存在 | 404 | `VERSION_NOT_FOUND` |

## 长转写切块与合并

1. `SAI_MINUTES_CHUNK_CHARS`（默认 6000，非法或非正值回退 6000）是每块的字数上限；总字数不超过上限时只处理一块。
2. 只在**说话人轮次边界**切块，块与块之间**重叠 2 个分段**（`overlap` 可调）。
3. 每块独立抽取，输出与最终结果**同构**（`summary/needs/decision_makers/next_steps/evidence_within_original`）。
4. 合并时对 `needs`（`need_type+description`）、`next_steps`（`action+owner_side`）、`decision_makers`（`person_ref+title+role`）去重；重叠分段带来的重复一并消除，同一项的 `evidence_seqs` 取并集并排序。
5. `evidence_seqs` 始终是**原始转写分段编号**（数据库 `sai_transcript_segment.seq`），不因切块而重编号。测试用 `seq = 1000..1199` 的 20000 字转写验证这一点。

单个分段本身超过上限时无法再切，独占一块（不会死循环、不会丢分段）。

## 版本与并发

- `sai_minute_version` 只追加：生成写 `version=1 source=ai_generated`，每次 PUT 写 `version=N+1 source=human_edit`，并更新 `review_status=confirmed`。
- 唯一约束 `(task_id, version)`；PUT 先 `SELECT ... FOR UPDATE` 锁任务行再算版本号，冲突时重试 3 次，最后兜底 `409 VERSION_CONFLICT`。
- 同一拜访同一来源（`visit_id + source_type + source_ref`）唯一：重复调用返回已有任务（`reused: true`）；并发生成由数据库唯一约束裁决，不会产生两个任务。
- `GET latest` 在该拜访所有任务的版本中取最新；`?version=N` 取指定版本。

## 复核队列

任务完成后推送 L1 复核队列，复核人为拜访负责人（`sai_visit.owner_id`）。生产环境对接 S5-GW 的复核队列；本仓库 `app/queue.py` 是进程内桩，测试断言 `level=L1`、`reviewer_id`、`version`。

## 数据模型

`SaiVisit` / `SaiRecording` / `SaiTranscriptSegment` / `SaiTask` / `SaiMinuteVersion`，均含平台统一列 `id(UUID)/org_id/site_id/created_at/created_by/updated_at/deleted_at`（软删除）。`sai_recording.consent_status` 记录「告知校验」，`sai_visit.consent_revoked` 表示已撤回同意。

Schema 由 Alembic 管理：`migrations/versions/0001_minutes.py` 建 5 张表与全部唯一约束/索引，测试与 CI 都从空库 `upgrade head → downgrade base → upgrade head` 重建后跑 `alembic check`（输出 `No new upgrade operations detected.`），ORM 与迁移不一致会直接让门禁失败。

## 运行与测试

本地（脚本会拉起本仓库专用的 PostgreSQL 16.4 实例，SCRAM 认证，端口 55889，跑完自动停止）：

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
sh scripts/test.sh          # PG16.4 → alembic upgrade/downgrade/check → ruff → mypy → pytest
sh scripts/residual_check.sh
```

已有 PostgreSQL（16.x）时，指定自己的 DSN 即可，无需脚本：

```sh
export PIC_TEST_DSN='postgresql+psycopg://postgres:maplesecret@127.0.0.1:5432/qa_2589'
python3 -m alembic upgrade head && python3 -m alembic check
python3 -m ruff check app tests tools
python3 -m mypy app tests
python3 -m pytest -q
```

启动服务：先 `alembic upgrade head`，再 `uvicorn app.main:app --port 8000`。

### 测试覆盖（AC → 测试）

| AC | 测试 |
| --- | --- |
| AC1 20000 字长转写切块、evidence_seqs 指向原始分段 | `test_20000_char_transcript_is_chunked_and_keeps_original_seqs`、`test_chunking_overlaps_two_turns`、`test_overlap_duplicates_removed_across_all_sections` |
| AC2 notes_text 20–5000 字边界 422 | `test_notes_length_bounds`、`test_two_sources_or_none_rejected` |
| AC3 已撤回录音同意 410 | `test_revoked_consent_returns_410`、`test_recording_state_guards` |
| AC4 PUT 版本 +1、旧版本可查 | `test_edit_bumps_version_and_old_version_remains`、`test_concurrent_edits_get_distinct_versions` |
| 幂等 / 租户 / 复核队列 | `test_same_source_returns_existing_task`、`test_concurrent_duplicate_generate_creates_one_task`、`test_tenant_scope_hides_other_org_visit`、`test_completion_pushes_l1_review_to_visit_owner` |
| 安全与隐私 | `tests/test_privacy.py`（无真实邮箱/电话、无凭据形态串、应用代码无外联库） |

结果原文见 `docs/test-results.txt`；复现步骤见 `docs/reproduce.md`。

## 对接点（本期用桩）

| 依赖 | 位置 | 说明 |
| --- | --- | --- |
| S5-GW 模型网关 | `app/minutes.py::extract_chunk` | 用同一 Schema 的模型调用替换关键词抽取；切块/合并/版本逻辑不变 |
| 复核队列 | `app/queue.py::ReviewQueue` | 推送 L1 复核，复核人 = 拜访负责人 |
| ASR 转写 | `sai_recording` / `sai_transcript_segment` | 假定转写完成且 `consent_status=acknowledged` 才可生成 |
| 对象存储 | 未使用 | 录音文件不在本单范围 |

## Data handling and safety

- **只用虚构数据**：仓库内的拜访、企业、人名、转写文本全部是合成样例；不含真实个人信息或企业信息，交付物不出现客户名称。
- **无外联**：应用代码不导入 `requests`/`httpx`/`aiohttp`/`urllib`/`socket`/`boto3`，运行时不向任何外部服务发送数据；`tests/test_privacy.py` 静态校验。
- **无凭据**：仓库不含密钥、令牌、私钥或真实账号。`scripts/env.sh` 中的 `maplesecret` 仅是本机一次性测试集群的临时口令，不是任何生产或用户凭据。
- **同意优先**：拜访 `consent_revoked=true` 时任何生成请求都返回 410；录音 `consent_status` 非 `acknowledged` 时拒绝生成（409）。
- **租户隔离**：带 `X-Org-Id` 的请求只能读写本组织拜访，其他组织一律 404，避免存在性泄漏。
- **留痕**：版本只追加，人工编辑与 AI 生成分别标记 `source`，可追溯。

## 已知边界

- 生成是同步完成的（便于演示与测试）；生产把 `extract_minutes` 放入 worker，接口先返回 202 + `status=queued`。
- 关键词抽取器只覆盖示例需求类型，不代表模型质量。
- 未实现鉴权中间件；`X-User-Id`/`X-Org-Id` 由网关注入，本单只消费。
