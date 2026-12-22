# redshift-mcp-skeleton

一个只读取数 MCP server 的开发骨架。它把“每个取数工具都要做的事”收进框架，把“怎么取数”留给写工具的人，并附带一组可选的 Amazon Redshift 取数积木和示例。

这是骨架，不是成品。它以本机 stdio 方式运行，没有任何网络监听。

## 三层结构

| 层 | 目录 | 性质 | 内容 |
|---|---|---|---|
| 框架核心 | `core/` | 固定，每次工具调用都经过 | 工具契约、调用者身份、统一的返回形状、错误分类、审计记录、约定检查 |
| 取数积木 | `redshift/` | 可选，自由组合 | 经 Redshift Data API 执行 SQL、会话变量、SQL 模板、表目录查询、只读语句守卫 |
| 工具集 | `tools/` | 按部署开关 | `explore`（探索用的 3 个工具）、`examples`（2 个示例固定工具） |

框架核心不知道数据从哪来。工具函数里用哪些积木、按什么顺序用、甚至完全不用（比如调用数据平台现有的 API），都由写工具的人决定。

```mermaid
flowchart TB
    M["MCP 客户端里的模型"] -- "stdio" --> S["server.py<br/>按环境变量组装"]
    S --> CORE
    subgraph CORE["core/ 框架核心（固定）"]
        direction LR
        C1["校验参数"] --> C2["注入调用者"] --> C3["调用工具函数"] --> C4["统一返回形状<br/>限制行数"] --> C5["错误分类"] --> C6["审计记录"]
    end
    C3 --> FN["tools/ 里的工具函数<br/>自己决定怎么取数"]
    FN -. "可选用" .-> KIT["redshift/ 取数积木"]
    FN -. "也可以不用" .-> OTHER["数据平台现有的 API 等"]
    KIT --> D["Redshift Data API<br/>（HTTPS，无需进 VPC）"] --> R["Redshift<br/>Serverless 工作组或预置集群"]
```

## 目录

| 路径 | 内容 |
|---|---|
| `src/redshift_mcp_skeleton/server.py` | 入口：按环境变量选择工具集、组装给模型的使用说明、启动 |
| `src/redshift_mcp_skeleton/core/contract.py` | 工具契约：`@tool` 装饰器 |
| `src/redshift_mcp_skeleton/core/tooling.py` | 每次调用的固定步骤 |
| `src/redshift_mcp_skeleton/core/caller.py` | 调用者对象 `Caller` 和本机模式的身份来源 |
| `src/redshift_mcp_skeleton/core/result.py` | 返回结果 `Result` 和统一的返回形状 |
| `src/redshift_mcp_skeleton/core/paging.py` | 大结果逐页返回：游标和它的归属检查 |
| `src/redshift_mcp_skeleton/core/errors.py` | 五类错误 |
| `src/redshift_mcp_skeleton/core/audit.py` | 审计记录 |
| `src/redshift_mcp_skeleton/core/conventions.py` | 约定检查，启动时和单元测试里都会跑 |
| `src/redshift_mcp_skeleton/core/params.py` | 自带校验的参数类型，如月份、前 N 名 |
| `src/redshift_mcp_skeleton/redshift/data_api.py` | Data API 客户端：提交、轮询、分页、超时取消、只读事务、参数绑定、会话变量 |
| `src/redshift_mcp_skeleton/redshift/templates.py` | SQL 模板加载 |
| `src/redshift_mcp_skeleton/redshift/catalog.py` | 列出可读的表、查看列和样例 |
| `src/redshift_mcp_skeleton/redshift/guard.py` | 只读语句守卫 |
| `src/redshift_mcp_skeleton/redshift/config.py` | 连接配置，全部来自环境变量 |
| `src/redshift_mcp_skeleton/tools/explore.py` | 工具集 `explore` |
| `src/redshift_mcp_skeleton/tools/examples.py` | 工具集 `examples`，SQL 模板在 `tools/sql/` |
| `tests/` | 单元测试，不需要 AWS 账号即可运行 |
| `scripts/smoke_test.py` | 连真实 Redshift 的端到端冒烟测试，只读 |
| `examples/sql/` | 示例 SQL：只读授权、物化视图、行级安全、动态脱敏 |
| `examples/agents/` | 调用例子：纯 MCP 客户端脚本、Strands Agent、现成客户端的配置，以及“能调用哪些工具”的清单 |
| `.mcp.json.example` | MCP 客户端配置示例 |

## 前置条件

- Python 3.10 及以上，[uv](https://docs.astral.sh/uv/)。
- 一个 Redshift Serverless 工作组，或一个预置集群。
- 本机有可用的 AWS 凭证（AWS SDK 默认凭证链能找到即可）。
- 一个只读身份，包含两部分：
  - IAM 侧：调用 Data API 的权限，见“IAM 权限”一节。
  - 数据库侧：只对开放的 schema 有 SELECT 权限，见 `examples/sql/grants_reader.sql`。

## 快速开始

1. 安装依赖并跑单元测试。

   ```bash
   uv sync
   ```

   ```bash
   uv run pytest
   ```

2. 设置环境变量（以 Serverless 加只读角色为例，尖括号内换成你自己的值），跑冒烟测试。

   ```bash
   export REDSHIFT_MCP_WORKGROUP=<工作组名>
   export REDSHIFT_MCP_DATABASE=<数据库名>
   export REDSHIFT_MCP_ROLE_ARN=<只读 IAM 角色的 ARN>
   export REDSHIFT_MCP_REGION=<区域>
   ```

   ```bash
   uv run python scripts/smoke_test.py
   ```

3. 接入 MCP 客户端：把 `.mcp.json.example` 复制为客户端要求的配置文件，填入路径和环境变量。`.mcp.json` 已列入 `.gitignore`，因为它会带上你的账号信息。

4. 看调用例子：`examples/agents/README.md` 说明能调用哪些工具、怎么调。不带模型的客户端脚本可以直接跑：

   ```bash
   uv run python examples/agents/call_tools.py --toolsets examples --list
   ```

## 配置

全部通过环境变量传入，没有配置文件。

| 环境变量 | 必填 | 说明 |
|---|---|---|
| `REDSHIFT_MCP_WORKGROUP` | 二选一 | Redshift Serverless 工作组名 |
| `REDSHIFT_MCP_CLUSTER_ID` | 二选一 | 预置集群标识符 |
| `REDSHIFT_MCP_DATABASE` | 是 | 数据库名 |
| `REDSHIFT_MCP_ROLE_ARN` | 否，推荐 | 每次调用前先切换到这个 IAM 角色 |
| `REDSHIFT_MCP_DB_USER` | 否 | 仅预置集群：以该数据库用户登录（临时凭证） |
| `REDSHIFT_MCP_SECRET_ARN` | 否 | 以 Secrets Manager 密钥里的用户名密码登录 |
| `REDSHIFT_MCP_REGION` | 否 | 区域；不填则用 AWS SDK 默认值 |
| `REDSHIFT_MCP_PROFILE` | 否 | AWS profile；不填则用 AWS SDK 默认凭证链 |
| `REDSHIFT_MCP_MAX_ROWS` | 否 | 一条语句所有页加起来最多取回的行数，默认 1000，即不分页。工具只能要得更少，不能更多 |
| `REDSHIFT_MCP_TIMEOUT` | 否 | 语句超时秒数，超时后取消，默认 300 |
| `REDSHIFT_MCP_ALLOW_SUPERUSER` | 否 | 设为 `1` 时允许以数据库超级用户身份服务，不推荐 |
| `REDSHIFT_MCP_TOOLSETS` | 否 | 启用哪些工具集，逗号分隔，默认 `explore` |
| `REDSHIFT_MCP_CALLER_ID` | 否 | 本机模式下“替谁查”的用户标识；不设置时，按用户取数的工具拒绝服务 |

## 每次工具调用经过的步骤

写工具的人只写第 3 步，其余由框架对所有工具统一执行。

| 步骤 | 做什么 | 例子 |
|---|---|---|
| 1 校验参数 | 按类型注解校验，不合格的值到不了数据平台 | 月份必须是 `YYYY-MM`，大区必须是枚举值之一 |
| 2 注入调用者 | 从服务端的身份来源取得调用者，传给工具函数 | 模型看到的参数表里没有用户标识 |
| 3 调用工具函数 | 先过 `before` 检查（如果有），再取数，方式自定 | 见“对所有工具生效的检查”和“怎么写一个工具” |
| 4 统一返回形状 | 按行数和大小截断，并说明是否截断 | 见“返回结果” |
| 5 错误分类 | 把失败归入五类之一，告诉模型下一步该做什么 | 见“错误分类” |
| 6 审计记录 | 通过第 1 步的调用，成功或失败都写一条 | 见“审计记录” |

## 怎么写一个工具

写一个函数，加 `@tool`，并把它列入所在模块的 `TOOLS`。写在你自己的项目里时，用“写自己的入口”一节的办法接入，并把下面的 `..core`、`..redshift` 换成 `redshift_mcp_skeleton.core`、`redshift_mcp_skeleton.redshift`。

```python
from ..core import Caller, Result, tool
from ..core.params import TopN
from ..redshift import SqlTemplates, default_api

@tool(toolset="examples", max_rows=100)
def top_customers_by_cost(caller: Caller, top_n: TopN = 10) -> Result:
    """The customers with the highest cumulative service cost, among those the current user may see."""
    return default_api().read_only(
        SQL.get("top_customers_by_cost"),
        {"top_n": top_n},
        session_vars={"app.user_id": caller.user_id},
    )
```

契约由三部分组成：

| 部分 | 写在哪 | 作用 |
|---|---|---|
| 名称和描述 | 函数名和文档字符串 | 模型据此决定是否调用这个工具 |
| 参数 | 类型注解 | 生成模型看到的参数表，并在调用前校验 |
| 行数上限、所属工具集、审计方式、是否接收 SQL、是否分页 | `@tool(...)` 的参数 | `max_rows`、`toolset`、`log_args`、`free_sql`、`paged` |

函数返回 `Result`（表格数据）或 `dict`（非表格数据）。被 `@tool` 装饰后它仍是普通函数，可以直接调用和测试。

约定检查会在启动时拒绝不合规的工具，并说明原因：

| 约定 | 原因 |
|---|---|
| 不能有名为 `user_id`、`username`、`tenant_id` 等的参数 | 模型能填的标识，模型就能改。身份只能来自 `Caller` 类型的参数 |
| 调用者参数只能写成 `Caller`，不能写成 `Caller \| None`、`Annotated[Caller, ...]` 或子类 | 换了写法，它就成了模型可以填的普通参数。没有调用者时框架会直接拒绝，不需要写成可选 |
| `@tool` 必须写在所有装饰器的最上面 | 写在它上面的装饰器（如权限检查）经 MCP 调用时不会执行 |
| 执行模型所写 SQL 的工具要标 `free_sql=True`，且不能与带 `Caller` 的工具同时启用 | 能写 SQL 的一方可以自己改写“当前用户”，读到别人的数据 |
| 不能写成 `async def` | 框架不会等待它的结果，每次调用都会失败 |
| `@tool(toolset=...)` 与所在工具集的名字一致 | 不一致时工具不会出现，也没有提示 |
| 每个参数都要有类型注解 | 没有类型就没有校验 |
| 必须有描述 | 模型靠描述选工具 |
| 名称为小写下划线，不重复 | 客户端按名称区分工具 |
| `max_rows` 在 1 到 1000 之间 | 防止一次返回过多数据 |
| 不能用 `*args`、`**kwargs` | 模型看不到这样的参数 |

### 同一个问题的三种取数写法

框架对它们一视同仁。前两种在 `tools/examples.py` 里有实现。

| 写法 | 做法 | 适用 |
|---|---|---|
| SQL 模板加参数绑定 | `api.read_only(SQL.get(名字), {参数})` | 所有人看到的数据相同 |
| SQL 模板加会话变量 | 再加 `session_vars={"app.user_id": caller.user_id}`，由数据库的行级安全策略过滤 | 不同用户看到不同的行 |
| 调用现有接口 | 函数体里调用数据平台已有的 API，把结果装进 `Result` | 数据平台已经有成熟的取数服务 |

## 调用者身份

“替谁查”由服务端确定，再传给工具函数，永远不是工具参数。

| 运行方式 | 身份来源 | 状态 |
|---|---|---|
| 本机 stdio，一人一个进程 | 环境变量 `REDSHIFT_MCP_CALLER_ID`，由 MCP 客户端配置写入，模型改不了 | 已包含 |
| 多人共用的远程服务 | 逐个请求校验凭证（例如网关转发的令牌），用校验过的声明生成 `Caller` | 未包含，见“没有包含的部分” |

身份来源就是一个返回 `Caller` 或 `None` 的函数，作为 `identity` 传给 `server.main`（见“写自己的入口”）。换身份来源不需要改任何工具。它必须是普通函数，不能是 `async def`。返回其他东西（如字符串）或用户标识为空时，调用在执行工具前就被拒绝，并写入审计。

拿不到身份时，声明了 `Caller` 参数的工具直接拒绝，工具函数不会执行。没有声明 `Caller` 参数的工具不受影响。

## 对所有工具生效的检查

谁能用哪个工具、每分钟最多调几次，这类规则写成一个函数，作为 `before` 传给 `server.main`（见“写自己的入口”）。它在确定调用者之后、执行工具之前运行，对每个工具都生效，不会漏掉某一个。

```python
def only_analysts(spec, caller, arguments):
    if spec.name == "query" and (caller is None or caller.claims.get("role") != "analyst"):
        raise NotAllowed("only analysts may run free-form SQL")
```

- 放行就什么都不返回，拒绝就抛出 `NotAllowed`、`TryAgainLater` 等异常。拒绝会照常写审计记录。
- 检查本身出错，或返回了任何值（例如 `return False`、误写成 `async def`），调用都会被拒绝。
- 取下一页的 `fetch_page` 也会经过它。按名单放行时，别忘了把 `fetch_page` 加进去。
- 它看不到执行结果，不能用来统计行数或耗时，这些请从审计记录里取。
- 只支持一个函数。要做多项检查，在这个函数里依次调用。

## 返回结果

表格数据统一为下面的形状。`as_of` 和 `notes` 由取数的一方提供，框架只负责放在固定位置。

```json
{
  "columns": ["month", "order_cnt", "cost_sum", "sla_rate_pct"],
  "rows": [["2026-01", 2833, 66680774, 73.42]],
  "row_count": 1,
  "truncated": false,
  "as_of": "2026-12",
  "notes": ["sla_rate_pct = 100 * SUM(sla_met_cnt) / SUM(order_cnt); cost_sum = parts + labor cost"]
}
```

| 字段 | 何时出现 | 含义 |
|---|---|---|
| `columns`、`rows`、`row_count`、`truncated` | 总是 | 列名、行、本页行数、本页之后是否还有数据 |
| `total_rows` | 仅在截断时 | 数据源实际产生的行数 |
| `next_cursor` | 还有下一页时 | 交给 `fetch_page` 取下一页，见“分页” |
| `as_of` | 数据源提供时 | 数据截至什么时候 |
| `notes` | 数据源提供时 | 指标口径、注意事项 |

返回多少，由下面几个上限中最小的决定。`query` 的 `max_rows` 参数也算一个，它管所有页合计：

| 上限 | 在哪里设 | 默认 |
|---|---|---|
| 一条语句取回的行数，所有页合计 | 环境变量 `REDSHIFT_MCP_MAX_ROWS` | 1000 |
| 一个工具一次返回的行数 | `@tool(max_rows=...)` | 200 |
| 任何工具一次返回的行数 | `core/result.py` 的 `HARD_MAX_ROWS` | 1000 |
| 任何工具一次返回的大小 | `core/result.py` 的 `MAX_RESULT_CHARS`，按紧凑 JSON 的字符数计 | 200000 |

超过大小上限时减少行数，标为截断，并在 `notes` 里说明；一行都放不下时返回 `invalid_input`。返回 `dict` 的工具没有行可减，超过大小直接返回 `invalid_input`。表格数据要用 `Result` 返回：带 `rows` 键的 `dict` 会被当作工具缺陷。

### 分页：程序逐页取大结果

声明了 `@tool(paged=True)` 的工具，一页放不下时会带上 `next_cursor`。把它交给 `fetch_page` 就得到下一页，直到某一页没有 `next_cursor`。`query` 已开启；只要启用的工具里有一个分页，`fetch_page` 就会自动出现。

运维决定总量，例如允许取 1 万行：

```bash
export REDSHIFT_MCP_MAX_ROWS=10000
```

程序里的写法（`session` 是 MCP 客户端会话）：

```python
import json

async def all_rows(session, sql, max_rows=10_000):
    result = await session.call_tool("query", {"sql": sql, "max_rows": max_rows})
    while True:
        text = result.content[0].text
        if result.is_error:
            raise RuntimeError(text)
        page = json.loads(text)
        for row in page["rows"]:
            yield row
        if "next_cursor" not in page:
            return  # page["truncated"] 为 true 表示到了上限，后面还有数据
        result = await session.call_tool("fetch_page", {"cursor": page["next_cursor"]})
```

- SQL 只执行一次，各页来自同一份结果，不会重复或遗漏。
- 游标是随机值，只对拿到它的调用者有效。换人使用、过期、编造，得到的都是同一句 `invalid_input`。
- 游标 15 分钟内可重复使用，所以某一页失败后可以原样重试。权限在这期间被收回时，已经查出的结果仍能取完。
- 游标存在服务进程里，重启后失效，最多同时保留 100 个。多实例部署时，后续请求要回到同一个实例。
- 分页是给程序用的。模型翻页会把每一页都留在上下文里，要回答问题应在 SQL 里汇总。

自己的数据源也能分页：一次拿全就把所有行放进 `Result`；想边取边读，就给 `Result.more` 一个函数，返回后面的行。

## 错误分类

失败时返回给模型的文字以类别开头，模型据此决定下一步。

| 类别 | 含义 | 模型该做什么 | 例子 |
|---|---|---|---|
| `invalid_input` | 参数不对 | 改参数重试 | `invalid_input: start_month 2026-05 is after end_month 2026-01` |
| `not_allowed` | 当前用户无权查看 | 告诉用户，不重试 | `not_allowed: the database does not let this server read that data` |
| `try_again_later` | 暂时性故障 | 稍后重试 | 语句超时、被限流 |
| `setup_required` | 需要运维修复配置 | 告诉用户要修什么 | 凭证过期、缺少环境变量 |
| `internal` | 缺陷或未预料的失败 | 把编号告诉用户 | `internal: unexpected failure, reference 3fa1c2d4. Details are in the server log.` |

`internal` 类的原始错误不会返回给模型，只按编号写进服务端日志。固定工具的 SQL 执行失败属于这一类；模型自己写的 SQL 执行失败则归入 `invalid_input`，并带上数据库的报错，方便模型改正。

数据库拒绝访问时，固定工具只返回一句中性的话，数据库原文（含对象名）写进服务端日志，编号记在审计记录的 `reference` 里。`explore` 的工具返回原文，因为 SQL 或表名本来就是模型写的。

工具函数里直接抛出 `core` 导出的对应的异常即可，例如参数不对时抛 `InvalidInput`。其他异常都归入 `internal`，包括 `ValueError`：很多库也会抛它，原文可能含内部地址。只想让运维看到的内容放进 `detail`，如 `NotAllowed("...", detail=原文)`。来自其他库的异常可以通过翻译函数归类，`redshift/data_api.py` 的 `translate_aws_error` 是一个例子。

## 审计记录

通过参数校验的每次调用写一条 JSON，不论成功还是失败，输出到名为 `redshift_mcp_skeleton.audit` 的日志器，默认进 stderr。

```json
{"time": "2026-12-21T16:31:44.008+00:00", "tool": "top_customers_by_cost", "caller": "u_east", "outcome": "ok", "duration_ms": 1312, "arguments": {"top_n": 2}, "row_count": 2, "truncated": false, "source_ref": "<语句编号>"}
```

- `source_ref` 是数据源那边的请求编号，不返回给模型。用积木取数时，它是 Data API 的语句编号，24 小时内可用同一个 IAM 角色执行 `aws redshift-data describe-statement --id <语句编号>`，在 `SubStatements` 里查到 Redshift 查询编号（不读表的语句，如 `SELECT 1`，编号为 0）。返回 `dict` 的工具成功时没有这一项。
- 结果数据从不进入审计记录。
- 参数值默认记录，超过 4000 个字符的截断，并标明原来有多少字符。参数可能含自由文本或个人信息的工具，设 `@tool(log_args=False)`，这时只记录参数名。
- `log_args` 只管审计记录。数据库报错可能引用参数值，这类原文会进服务端日志，所以要限制谁能读服务端日志。
- 要把记录送到自己的审计系统，给这个日志器加一个处理器即可。

## 工具集

一次部署启用的是工具集，不是单个工具。

| 工具集 | 工具 | 用途 |
|---|---|---|
| `explore`（默认） | `list_tables`、`describe_table`、`query` | 开发和探索。模型可以写任意只读 SQL |
| `examples` | `region_monthly_trend`、`top_customers_by_cost` | 示例固定工具，针对 `examples/sql` 里的示例数据集市 |

```bash
export REDSHIFT_MCP_TOOLSETS=examples
```

**`explore` 不能与 `examples` 同时启用，否则服务拒绝启动。** `query` 执行模型写的 SQL，能自己写入会话变量，行级安全策略就拦不住它。凡是执行模型所写 SQL 的工具，都要标 `@tool(free_sql=True)`，启动检查据此判断。

分成两个服务运行时，还要使用不同的数据库角色：如果 `explore` 那个服务的角色也能读按用户过滤的视图，限制同样会失效。

### 写自己的入口

加自己的工具不需要改 `src/`。在你的项目里写一个模块，提供 `TOOLS`（工具函数列表）和 `INSTRUCTIONS`（给模型的用法说明），再写一个入口：

```python
# my_server.py
from redshift_mcp_skeleton import server
from redshift_mcp_skeleton.core import NotAllowed

import sales  # 你的模块：TOOLS 和 INSTRUCTIONS

def only_managers(spec, caller, arguments):
    if caller is None or not caller.user_id.startswith("mgr_"):
        raise NotAllowed("managers only")

server.main(
    toolsets={"sales": sales},
    before=only_managers,
    data_rules="Amounts are in EUR. Never average a ratio.",
)
```

客户端配置里把启动命令换成 `python my_server.py`。能替换的部分：

| 参数 | 作用 | 不传时 |
|---|---|---|
| `toolsets` | 可用的工具集。`REDSHIFT_MCP_TOOLSETS` 从中挑选，没设就全部启用 | 自带的工具集，默认启用 `explore` |
| `identity` | 当前调用替谁查 | 读 `REDSHIFT_MCP_CALLER_ID` |
| `before` | 对所有工具生效的检查 | 无 |
| `translators` | 把你自己数据源的异常归入五类错误 | 只处理 AWS 错误 |
| `data_rules` | 告诉模型你的数据规则，如单位和口径 | 示例数据的规则 |

想保留自带的工具集，写成 `toolsets={"explore": explore, "sales": sales}`，其中 `explore` 来自 `redshift_mcp_skeleton.tools`。连接配置始终从进程的环境变量读取，不能作为参数传入。

`explore` 的三个工具：

| 工具 | 输入 | 返回 | 说明 |
|---|---|---|---|
| `list_tables` | `schema`（可选） | schema、表名、类型（TABLE / VIEW） | 只列出当前数据库用户有 SELECT 权限的对象。物化视图显示为 VIEW，外部表不在其中 |
| `describe_table` | `name`，如 `mart.mv_service_monthly` | 列名、类型、3 行样例 | 名字只接受 `表` 或 `schema.表` 的形式 |
| `query` | `sql`，`max_rows`（默认 200，超过 1000 时分页） | 统一的表格形状 | 只接受单条 SELECT / WITH / SHOW / EXPLAIN |
| `fetch_page` | `cursor` | 同 `query` | 取下一页。由框架提供，不属于某个工具集 |

所有工具都带只读标注（`read_only_hint`），客户端可据此决定是否免确认。

## 取数积木

| 积木 | 位置 | 作用 |
|---|---|---|
| `DataApi.read_only(sql, params, session_vars=...)` | `redshift/data_api.py` | 过守卫，在只读事务里执行，绑定参数，可先写会话变量。模板和模型写的 SQL 都用它 |
| `SqlTemplates` | `redshift/templates.py` | 从 `.sql` 文件加载模板，加载时检查它是单条只读语句，并列出占位符 |
| `catalog` | `redshift/catalog.py` | 列出可读对象、查看列和样例 |
| `guard` | `redshift/guard.py` | 只读语句检查，可单独使用 |
| `open_api(settings)` | `redshift/__init__.py` | 创建一个 `DataApi`，并确认数据库用户不是超级用户，确认不了就拒绝。连接第二个 Redshift 时用它，不要直接创建 `DataApi` |
| `default_api()` | 同上 | 本进程共用的 `DataApi`，首次使用时按环境变量调用 `open_api` |

### 按用户过滤：会话变量加行级安全

`read_only` 的 `session_vars` 把一次调用拼成一个批量请求，在同一个事务里先写变量再查询：

```sql
BEGIN READ ONLY;
SELECT set_config('app.user_id', :session_var_0, TRUE);   -- 值是绑定参数，TRUE 表示只在本事务内有效
SELECT ... FROM agent.v_customer_service ...;              -- 数据库的行级安全策略按 app.user_id 过滤
ROLLBACK;
```

每个批量请求是一个独立的数据库会话，所以变量不会留到下一次调用，不同用户之间不会串。数据库侧的建法见 `examples/sql/security/`。

以下行为在 Redshift Serverless 上实测过：

| 情况 | 结果 |
|---|---|
| 用户在映射表里有 1 个大区 | 只返回该大区的行 |
| 用户在映射表里有 2 个大区 | 返回这 2 个大区的行 |
| 用户不在映射表里 | 0 行 |
| 没有写会话变量 | 0 行 |
| 只读角色直接读映射表 | `permission denied` |
| 挂了脱敏策略的列 | 只读角色读到的是脱敏后的值，管理员读到原值 |
| 策略里声明的列类型与视图的列类型长度不同 | 挂策略时报错，必须完全一致 |
| 只读角色对底层汇总表也有 SELECT 权限 | 直接读底层表不受视图上的策略约束 |

最后一行意味着：要让按用户过滤真正生效，只读角色应当只被授予放数据产品视图的那个 schema。

## 登录方式

Data API 以谁的身份登录数据库，取决于配置了哪些变量。

| 配置组合 | 登录后的数据库用户 | 额外需要的 IAM 权限 | 验证状态 |
|---|---|---|---|
| 工作组 | 调用者的 IAM 身份，角色对应 `IAMR:<角色名>`，用户对应 `IAM:<用户名>` | `redshift-serverless:GetCredentials` | 已在真实环境实测 |
| 集群 | 同上 | `redshift:GetClusterCredentialsWithIAM` | 仅单元测试 |
| 集群 + `DB_USER` | 指定的数据库用户 | `redshift:GetClusterCredentials` | 仅单元测试 |
| 工作组或集群 + `SECRET_ARN` | 密钥里的用户 | `secretsmanager:GetSecretValue` | 仅单元测试 |

“仅单元测试”指参数组装有测试覆盖，但没有连过真实的预置集群或密钥。首次用于这些方式时，请先跑 `scripts/smoke_test.py`。

**不要让 server 以数据库超级用户身份运行。** 超级用户不受任何 GRANT 和行级安全策略限制。实测中，IAM 管理员不切换角色直接经 Data API 连 Redshift Serverless，登录后就是超级用户。所以 `default_api()` 在第一次使用时会检查当前数据库用户，是超级用户就拒绝服务。推荐做法是配置 `REDSHIFT_MCP_ROLE_ARN`，指向一个专用的只读角色。

## IAM 权限

Serverless 加只读角色的策略示例（这一组合实测过）。尖括号内换成你自己的值。

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "RunStatements",
      "Effect": "Allow",
      "Action": [
        "redshift-data:BatchExecuteStatement",
        "redshift-serverless:GetCredentials"
      ],
      "Resource": "arn:<partition>:redshift-serverless:<region>:<account-id>:workgroup/<workgroup-id>"
    },
    {
      "Sid": "ReadOwnStatements",
      "Effect": "Allow",
      "Action": [
        "redshift-data:DescribeStatement",
        "redshift-data:GetStatementResult",
        "redshift-data:CancelStatement"
      ],
      "Resource": "*"
    }
  ]
}
```

- 第二段的资源只能写 `*`，但 Data API 只允许提交语句的那个身份查看和取回自己的语句。
- 预置集群需要把 `redshift-serverless:GetCredentials` 换成上表对应的权限，资源 ARN 的写法以 AWS 官方文档为准。
- 只读角色的信任策略请写明允许切换的具体身份，不要写成整个账号。

## 三层只读保护

三层相互独立，任何一层失守，另外两层仍然有效。

| 层 | 位置 | 拦住什么 | 例子 |
|---|---|---|---|
| 语句守卫 | 本机，`redshift/guard.py` | 写语句、多语句、会话控制、无法解析的 SQL | `DELETE …`、`SELECT 1; DROP …`、`SELECT … INTO t` 在本机被拒，不会发出 |
| 只读事务 | Redshift | 守卫漏判的任何写入 | 语句夹在 `BEGIN READ ONLY` 和 `ROLLBACK` 之间执行，写入报 `transaction is read-only` |
| 数据库授权 | Redshift | 读取未开放的数据 | 读明细层报 `permission denied for schema …` |

第三层是真正的安全边界。前两层的作用是尽早给出清楚的报错，并在授权配置出错时兜底。

语句守卫靠禁用清单工作，清单不可能穷尽；只读事务也拦不住改写会话变量的 `set_config`。所以不要指望前两层把不同用户的数据隔开，见“工具集”一节的启用规则。

## 教模型认识你的数据

模型在每个会话开始时读一次使用说明，它由三段拼成：

| 段 | 位置 | 内容 |
|---|---|---|
| 框架说明 | `server.py` 的 `ABOUT` | 返回形状和错误类别的含义，一般不用改 |
| 工具集说明 | 各工具集模块的 `INSTRUCTIONS` | 这组工具怎么用，只有启用的工具集才会出现 |
| 数据规则 | `server.py` 的 `DATA_RULES` | 读哪个 schema、指标怎么聚合、维度取值长什么样。现有内容是示例，请替换 |

## 示例 SQL

`examples/sql/` 是一套医疗设备售后服务场景的示例，数据为合成数据。

| 文件 | 内容 | 验证状态 |
|---|---|---|
| `grants_reader.sql` | 只读数据库角色的授权，带占位符 | 由实测过的版本改写成占位符 |
| `marts/10_mv_service_monthly.sql` | 工单月度汇总，增量刷新的物化视图 | 同上 |
| `marts/20_mv_region_yearly.sql` | 大区年度汇总，建在月度汇总之上的嵌套物化视图 | 同上 |
| `marts/30_mv_customer_service.sql` | 客户服务画像 | 同上 |
| `marts/40_mv_install_base.sql` | 装机保有量 | 同上 |
| `queries/*.sql` | 2 条可直接交给 `query` 工具执行的取数 SQL | 冒烟测试覆盖 |
| `security/10_schema_and_scope.sql` | 给 Agent 读的专用 schema，数据范围映射表和 3 个示例用户 | 文件本身在 Redshift Serverless 上执行过 |
| `security/20_product_view.sql` | 数据产品视图 | 同上 |
| `security/30_row_level_security.sql` | 行级安全策略，按会话变量 `app.user_id` 过滤 | 同上 |
| `security/40_masking.sql` | 动态脱敏策略，客户名只留前两个字 | 同上 |
| `security/90_cleanup.sql` | 删除 `security/` 建的全部对象 | 同上 |

`security/` 下的文件里，`<reader_role>` 要换成你的只读数据库角色名。

要跑 `examples` 工具集和 `scripts/smoke_test.py --examples`，需要先建好 `marts/` 的物化视图和 `security/10` 到 `40` 的对象。

设计要点：指标只存可累加的 SUM 和 COUNT，比率在查询时用 `SUM(分子) / SUM(分母)` 计算，这样物化视图可以增量刷新，上卷结果也不会算错。

## 没有包含的部分

| 内容 | 说明 |
|---|---|
| 远程 HTTP 接入 | 骨架只有本机 stdio。改成网络服务会新增监听端口，需要按你所在组织的安全规范处理认证和网络暴露 |
| 校验网关令牌的身份来源 | 多人共用时必须有。在此之前不要把 `REDSHIFT_MCP_CALLER_ID` 这种进程级身份用于多人共用的服务 |
| 谁能调用哪个工具 | 骨架不含规则，只提供接入点，见“对所有工具生效的检查” |
| 结果缓存 | 未包含。自己加时，缓存键必须包含调用者，否则会把一个用户的结果返回给另一个用户 |
| 按用户限流、调用指标 | 未包含。限流可以写在 `before` 里，指标可以从审计记录里取 |

## 已知限制

- 每次工具调用约 1 到 2 秒，首次调用更久。时间主要花在 Data API 的提交和轮询上，而不是 Redshift 执行。
- 单次最多返回 1000 行、约 20 万字符，更多的行要分页取。几十万行以上的导出不适合走这里。
- `REDSHIFT_MCP_TIMEOUT` 只限制 SQL 执行，不限制结果传输。Data API 一页可能有上万行，网络慢时大结果会传很久，所以服务要部署在离 Redshift 近的地方。
- 批量请求里的参数绑定需要较新的 AWS SDK。本项目在 boto3 1.45.3 上实测，依赖声明也以此为下限。
- 绑定参数只接受文字、数字、布尔值和日期。空值（`None`）和列表会直接报错，否则会被当成文字 `None`，查出 0 行却没有提示。空字符串返回 `invalid_input`，因为 Data API 不接受。可选的过滤条件请用另一个 SQL 模板，或约定一个特殊值，例如 `WHERE (:region = 'ALL' OR region = :region)`。
- 语句守卫不接受美元符号引用的文本（`$$...$$`），请用单引号。
- SQL 模板的占位符不能以守卫禁用的关键字命名，例如 `:start`、`:set`。改用 `:start_date` 这样的名字。
- 参数类型不合格时的报错文字由 MCP 开发包生成，不带类别前缀，但同样会在工具函数执行前拦下。这类调用也没有审计记录，因为框架还没有接手。
- `list_tables` 读的是系统目录表 `pg_class`，不包含外部表（Spectrum）。
- `describe_table` 的类型取自结果集元数据，例如 `varchar`、`int8`、`numeric`，不带长度和精度。对开启了行级安全的视图，没有会话变量时样例为 0 行。
- `data_api.py` 里有一处针对 botocore 的规避：部分版本（见于 1.45.3）在语句失败时会把 Data API 返回的 `Error` 字段误当成自己的错误结构而崩溃。规避代码在没有该问题的版本上不产生影响。
- 冒烟测试只在 Redshift Serverless 加只读 IAM 角色的组合上跑过。
- `examples/agents/strands_agent.py` 依赖 Strands Agents，放在可选依赖组 `agents` 里，用 `uv run --group agents` 运行。服务本身不依赖它。
