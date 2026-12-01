# 沙垅铸模·砂型返修票补录窗口

基础设施 / 数据库 · InnoDB 间隙锁与并行出票 · 小型纯后端服务

沙垅铸模的 10 人返修调度班要在历史砂型票中补入漏票。班长批锁相邻票段时，录入岗偶尔等到超时，排班手册无法区分区间锁、单票锁和隔离级别。班组提交票号范围，数据库岗根据双会话回放给出工序建议。

## 模块

1. 返修票段建档
2. 批锁策略登记
3. 并行补票演练
4. 调度交接规则

## 核心机制

MySQL InnoDB 开两条真实连接，一方锁区间或主键，另一方用有限等待插入空档。Python 对照协议、连接隔离级别和错误码生成票务建议。

演练表独立创建并删除，使用两侧已提交锚点和一张新票。补录无论成功或超时均回滚。

### 锁法换版（先实测，后切换）

锁法是一份版本化定义：`rr_range`、`rc_range`、`rr_point` 三个协议各自的隔离级别和
`FOR UPDATE` 谓词（`range` 锁整段，`point` 只锁左锚点）。服务启动时会确保恰好有一个
`approved` 版本在用；原先三协议的行为被登记为初始锁法。

- **实测** `POST /api/strategies/{id}/trials`，请求 `{"candidate_id","batch_id"}`，用同一
  份已建档批次，把候选版本与**排队时**的在用版本逐协议回放对比。但凡某票「原先能补的被挡」
  或「原先预留的空档被放开」，该票记为 `mismatch`，实测判 `failed`，且接口返回出货号。
- **切换** `POST /api/strategies/{id}/switch`，请求 `{"candidate_id"}`。只有最近一次实测
  `passed` 且其是在用版本才允许切换；`switch_candidate` 在单条数据库事务内读—验—换，
  并发两次换版只会有一个成功。
- **并发与失效**：换版提交后，所有实测对象不是新在用版本的 `passed`/`running` 实测都标记
  `stale`。所以在用锁法一变，拿旧版做的实测会自动作废，需重新实测。可通过
  `GET /api/strategies/{id}/trials/stale` 查询作废与被换掉的实测。
- **排队版本固定**：`POST /api/runs` 在入队时记录当时的在用版本 `strategy_id`，之后即使换版，
  已排队的执行仍按排队时的版本运行。
- **查询**：`GET /api/strategies/in-use` 查在用版本；`GET /api/strategies/{id}/trials`、
  `GET /api/strategies/{id}/trials/{trial_id}` 查实测状态与不符票号。

## 启动

```bash
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T backend python -m scripts.seed_demo
```

API 网关 `http://127.0.0.1:18267`。直接后端端口为 `19267`，数据库端口为 `17767`。
查看 `/health`、`/api/profile` 和 `/openapi.json`。各端口默认仅监听本地回环地址。

| 服务 | 职责 |
|---|---|
| gateway | NGINX API 反向代理 |
| backend | Python 3.11、FastAPI、Pydantic、SQLAlchemy |
| worker | SQL 持久队列、业务执行和运行证据 |
| db | MySQL 8.0 / 输入、任务、证据和审计 |
| redis | Worker 心跳与依赖健康 |

## 演示权限

三个账户共用本地演示密码 `Xuzhe-lab-2026`。关闭 `SEED_DEMO` 后启动时跳过演示种子。
如需接入其他客户端，使用实际配置覆盖示例签名密钥及数据库口令。

| 账户 | 能力 |
|---|---|
| `viewer@demo.local` | 读取输入、任务和下载已完成证据 |
| `operator@demo.local` | 读取并提交输入和执行任务 |
| `admin@demo.local` | 以上权限及读取审计记录 |

## 业务交班剧本

1. 访问 `http://127.0.0.1:18267/health`，确认数据库与 worker 就绪。
2. POST `/api/auth/login` 取得操作员 JWT。随后的鉴权请求使用 `Authorization: Bearer <access_token>`。
3. GET `/api/batches` 获取交班样本 ID，再 GET `/api/batches/{id}` 读取输入和校验和。
4. POST `/api/batches` 保存这次交班快照，请求示例如下。
5. POST `/api/runs` 携带 `{"input_id":"<新批次 ID>"}` 创建后台执行。
6. GET `/api/runs/{id}` 直到状态为 `succeeded`。操作组锁住已存返修票 10 至 20，第二会话补录 16。复核仅 RR 区间策略报告 1205，值班长更新锁票交接规则。
7. GET `/api/runs/{id}/export` 下载 JSON。管理员可以从 `/api/audit` 查到创建、排队和完成记录。

### 换版演练示例

```bash
# 1) 登记候选锁法（此处把 rr_range 改成 READ COMMITTED 以演示差异）
CID=$(curl -s -X POST "$API/api/strategies" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"label":"候选锁法","definition":{"protocols":{
        "rr_range":{"isolation":"READ COMMITTED","predicate":"range"},
        "rc_range":{"isolation":"READ COMMITTED","predicate":"range"},
        "rr_point":{"isolation":"REPEATABLE READ","predicate":"point"}}}}' | jq -r .id)
# 2) 用已建档批次实测
curl -s -X POST "$API/api/strategies/$CID/trials" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"candidate_id\":\"$CID\",\"batch_id\":\"$BATCH\"}" | jq .
# 3) 查看实测结果与不符票号；通过后才切换
curl -s "$API/api/strategies/$CID/trials?limit=1" -H "Authorization: Bearer $TOKEN" | jq .
curl -s -X POST "$API/api/strategies/$CID/switch" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"candidate_id\":\"$CID\"}" | jq .
curl -s "$API/api/strategies/in-use" -H "Authorization: Bearer $TOKEN" | jq .
```

```json
{
  "label": "交班验证",
  "data": {
    "left_ticket": 10,
    "right_ticket": 20,
    "late_ticket": 16,
    "protocols": [
      "rr_range",
      "rc_range",
      "rr_point"
    ]
  }
}
```

## 目录与配置

- `backend/src/domain/` 包含业务规格、输入、样本和机制实现；`domain/strategy.py` 定义版本化锁法与初始版本。
- `backend/src/routes/`、`services/`、`repositories/` 对应接口、执行和存取；换版相关的存取在
  `repositories/strategies.py`、`repositories/trials.py`，实测执行在 `services/trials.py`。
- `backend/src/models.py` 定义用户、批次、锁法版本、实测与实测行、任务、运行证据与审计表。
- `backend/src/constants.py` 和 OpenAPI 定义角色、运行状态、锁法状态（candidate/approved/retired）
  与实测状态（queued/running/passed/failed/stale）。任务状态依次为 queued、running、succeeded 或 failed。
- `.env.example` 包含回环端口、数据库驱动、Redis 地址、JWT 与 seed 配置。
- 开发时可以用 `docker compose up -d --build backend worker` 单独迭代 Python 服务。BI 或其他下游可读取导出的 JSON。
- 停止并清除本次演示数据使用 `docker compose down -v --remove-orphans`。

## 许可证

本批项目使用 MIT License，见 LICENSE。
