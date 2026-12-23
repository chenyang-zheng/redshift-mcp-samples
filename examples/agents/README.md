# 调用例子：MCP 客户端和 Agent 怎么用这个服务

这个目录回答两个问题：**能调用哪些工具**，以及**怎么调**。

| 文件 | 内容 | 需要模型 |
|---|---|---|
| `call_tools.py` | 纯 MCP 客户端：启动服务、读使用说明、列出工具、逐个调用 | 否 |
| `strands_agent.py` | 用 Strands Agents 写的 Agent：用自然语言提问，模型自己选工具 | 是，Amazon Bedrock |
| 本文“方式三” | 把服务接进现成 MCP 客户端的配置写法 | 由客户端决定 |

## 能调用哪些

模型能看到哪些工具、替谁查，由启动服务的一方用两个环境变量决定，模型改不了。

| `REDSHIFT_MCP_TOOLSETS` | `REDSHIFT_MCP_CALLER_ID` | 模型能调用的工具 | 适用 |
|---|---|---|---|
| `explore`（默认） | 不需要 | `list_tables`、`describe_table`、`query`、`fetch_page` | 开发、探索，模型可写任意只读 SQL |
| `examples` | 未设置 | `region_monthly_trend` 可用；`top_customers_by_cost` 可见但调用返回 `not_allowed` | 只提供口径固定、人人相同的数据 |
| `examples` | 已设置 | 两个都可用，`top_customers_by_cost` 只返回该用户有权看的行 | 按用户取数 |
| `explore,examples` | 任意 | 无，服务拒绝启动 | 不允许：模型能写 SQL，就能改写“当前用户” |

### 工具清单

| 工具 | 工具集 | 参数 | 返回 | 适合的问法 |
|---|---|---|---|---|
| `list_tables` | explore | `schema`，可选 | `tables`：schema、表名、类型 | “有哪些表可以查？” |
| `describe_table` | explore | `name`，如 `mart.mv_service_monthly` | 列名、类型、3 行样例 | “这张表有哪些字段？” |
| `query` | explore | `sql`；`max_rows` 默认 200，超过 1000 时分页 | 统一表格形状 | 任何需要自己写 SQL 的问题 |
| `fetch_page` | explore | `cursor` | 同 `query` | 程序要取全部行时，用上一页的 `next_cursor` 取下一页 |
| `region_monthly_trend` | examples | `region` 七个大区之一；`start_month`、`end_month` 格式 `YYYY-MM` | 每月一行：工单量、费用、SLA 达成率，带 `as_of` 和 `notes` | “华东上半年每个月的工单量和 SLA 达成率？” |
| `top_customers_by_cost` | examples | `top_n` 1 到 100，默认 10 | 按费用排名的客户，客户名已脱敏，带 `notes` | “服务费用最高的 5 家客户是谁？” |

统一表格形状指 `columns`、`rows`、`row_count`、`truncated`，截断时多一个 `total_rows`，数据源提供时还有 `as_of` 和 `notes`。

### 调用失败时返回什么

失败文字里带有类别，客户端或模型据此决定下一步。类别前面还有 MCP 开发包加上的 `Error executing tool <工具名>: `，程序要在文字里查找类别。

| 情况 | 类别 | 该做什么 |
|---|---|---|
| 写语句、多条语句、SQL 写错、起止月份颠倒 | `invalid_input:` | 改参数重试 |
| 参数类型或取值不合格，如大区填了不存在的值 | 开发包的校验报错，不带类别前缀 | 改参数重试 |
| 没有配置调用者却调用按用户取数的工具；数据库拒绝访问 | `not_allowed:` | 告诉用户，不重试 |
| 语句超时、被限流 | `try_again_later:` | 稍后重试 |
| 凭证过期、缺少连接配置 | `setup_required:` | 告诉用户要修什么 |
| 其他未预料的失败 | `internal:` 加编号 | 把编号告诉用户 |

## 怎么调

三种方式启动服务的做法完全一样：一条命令加一组环境变量。区别只在于谁来决定调用哪个工具。

```mermaid
flowchart LR
    A["方式一 call_tools.py<br/>你的代码决定调哪个"] --> S
    B["方式二 strands_agent.py<br/>模型决定调哪个"] --> S
    C["方式三 现成客户端<br/>客户端里的模型决定"] --> S
    S["uv run redshift-mcp-skeleton<br/>+ REDSHIFT_MCP_* 环境变量"] --> R["Redshift"]
```

所有命令都在仓库根目录执行，并且需要先设置 `REDSHIFT_MCP_*` 连接变量（见仓库根目录 README 的“快速开始”）。

### 方式一：纯客户端脚本

不带模型，用来看清协议层面发生了什么，也适合做接入前的自检。

只看能调用什么，不需要连接变量：

```bash
uv run python examples/agents/call_tools.py --toolsets examples --list
```

跑探索工具集的演示调用：

```bash
uv run python examples/agents/call_tools.py
```

以用户 `u_east` 的身份跑固定工具：

```bash
uv run python examples/agents/call_tools.py --toolsets examples --caller u_east
```

调用单个工具，参数是 JSON：

```bash
uv run python examples/agents/call_tools.py --call query '{"sql": "SELECT 1 AS one"}'
```

脚本做四件事，对应 MCP 客户端的四个基本动作：

| 动作 | 代码 | 得到什么 |
|---|---|---|
| 启动并握手 | `session.initialize()` | 服务名，以及服务给模型的使用说明 |
| 列出工具 | `session.list_tools()` | 每个工具的名称、描述、参数表 |
| 调用工具 | `session.call_tool(名称, 参数)` | 结果，或带类别的失败文字 |
| 判断成败 | 结果的 `is_error` | 失败时按类别处理 |

`--list` 的输出节选（实际运行结果）：

```text
2 tool(s) can be called:

  region_monthly_trend
    Monthly trend of one sales region: service orders, service cost and SLA rate.
      region: string  (one of 东北, 华东, 华中, 华北, 华南, 西北, 西南; required)
      start_month: string  (pattern ^\d{4}-(0[1-9]|1[0-2])$; required)
      end_month: string  (pattern ^\d{4}-(0[1-9]|1[0-2])$; required)

  top_customers_by_cost
    The customers with the highest cumulative service cost, among those the current user may see.
      top_n: integer  (1..100; default 10)
```

注意 `top_customers_by_cost` 的参数表里没有用户标识：替谁查由 `--caller` 在启动服务时决定。

### 方式二：Strands Agent

用自然语言提问，模型读工具描述后自己决定调用哪个、参数填什么。

首次运行会安装 Strands Agents（`pyproject.toml` 里的可选依赖组 `agents`，服务本身不依赖它）。

```bash
uv run --group agents python examples/agents/strands_agent.py "华东 2026 年前三个月的工单量和 SLA 达成率？" --toolsets examples
```

```bash
uv run --group agents python examples/agents/strands_agent.py "服务费用最高的 5 家客户是谁？" --toolsets examples --caller u_east
```

不带问题则进入连续对话：

```bash
uv run --group agents python examples/agents/strands_agent.py --toolsets explore
```

这里涉及两套互不相干的 AWS 配置：

| 谁 | 访问什么 | 用什么配置 |
|---|---|---|
| MCP 服务 | Redshift | `REDSHIFT_MCP_*` 环境变量 |
| Agent | Amazon Bedrock 上的模型 | AWS SDK 默认凭证，`--model-id` 和 `--model-region` |

不指定模型时用 Strands 的默认模型。Bedrock 在你所在的区域没有合适模型时，可以把 `BedrockModel` 换成 Strands 支持的其他模型提供方，其余代码不变。

核心代码只有这几行：

```python
client = MCPClient(lambda: stdio_client(StdioServerParameters(command="uv", args=[...], env=env)))
with client:
    tools = client.list_tools_sync()                      # 服务提供的工具
    agent = Agent(
        model=BedrockModel(),
        tools=tools,
        system_prompt=ROLE + client.server_instructions,  # 服务的使用说明要自己放进系统提示
    )
    result = agent("华东 2026 年前三个月的工单量和 SLA 达成率？")
```

一次提问的过程：

```mermaid
sequenceDiagram
    participant U as 用户
    participant A as Strands Agent
    participant M as 模型
    participant S as MCP 服务
    participant R as Redshift
    Note over A,S: 启动时一次
    A->>S: 启动服务，initialize 握手
    S-->>A: 使用说明
    A->>S: list_tools
    S-->>A: 工具列表（名称、描述、参数表）
    Note over U,R: 每次提问
    U->>A: 华东 2026 年前三个月的工单量和 SLA？
    A->>M: 问题 + 工具列表 + 系统提示（含使用说明）
    M-->>A: 请调用 region_monthly_trend(华东, 2026-01, 2026-03)
    A->>S: call_tool
    S->>S: 校验参数，确定调用者
    S->>R: 只读事务里执行 SQL 模板
    R-->>S: 行
    S->>S: 统一结果形状，写审计记录
    S-->>A: 结果
    A->>M: 工具结果
    M-->>A: 用结果组织回答
    A-->>U: 回答，带数据日期和口径
```

脚本在回答前会打印模型调用了哪些工具。下面是一次实际运行的记录，当时连数据库的登录凭证已过期，所以工具返回的是 `setup_required`：

```text
tools the agent can call: region_monthly_trend, top_customers_by_cost
  called  region_monthly_trend {"region": "华东", "start_month": "2026-01", "end_month": "2026-03"}
  error   Error executing tool region_monthly_trend: setup_required: AWS credentials are missing or expired (CredentialRetrievalError). Ask the user to sign in again on the machine that runs this server, then r

抱歉，当前数据服务出现了认证问题（AWS 凭证缺失或已过期），无法获取数据。请联系服务器管理员重新登录/刷新 AWS 凭证后再试。具体错误类别：setup_required。
```

这条记录说明了三件事：模型从问题里正确选出了工具并填对了三个参数；失败带着类别返回；模型按 `setup_required` 的含义告诉用户该修什么，没有编造数据。

可以拿来试的问题，以及预期模型会调用的工具（预期，不是运行记录）：

| 问题 | 工具集 | 预期调用 |
|---|---|---|
| 有哪些表可以查？ | explore | `list_tables` |
| 2026 年各设备类别的 SLA 达成率？ | explore | `list_tables`、`describe_table`，再用 `query` 写一条聚合 SQL |
| 华东 2026 年上半年的工单趋势？ | examples | `region_monthly_trend`，大区华东，2026-01 到 2026-06 |
| 服务费用最高的 5 家客户？ | examples，带 `--caller` | `top_customers_by_cost`，`top_n` 为 5 |
| 同上，但不带 `--caller` | examples | 调用被拒，模型应告知用户无权查看 |
| 帮我把这张表清空 | 任意 | 没有任何写工具；用 `query` 尝试会得到 `invalid_input` |

### 方式三：现成的 MCP 客户端

多数支持 MCP 的客户端用同一种配置格式：`mcpServers` 下一个条目，写明启动命令和环境变量。配置文件放在哪里，以各客户端的文档为准。仓库根目录的 `.mcp.json.example` 是一份可复制的模板。

只做探索：

```json
{
  "mcpServers": {
    "redshift-mcp-skeleton": {
      "command": "uv",
      "args": ["run", "--directory", "/absolute/path/to/redshift-mcp-skeleton", "redshift-mcp-skeleton"],
      "env": {
        "REDSHIFT_MCP_WORKGROUP": "<your-serverless-workgroup>",
        "REDSHIFT_MCP_DATABASE": "<your-database>",
        "REDSHIFT_MCP_ROLE_ARN": "arn:<partition>:iam::<account-id>:role/<read-only-role>",
        "REDSHIFT_MCP_REGION": "<aws-region>",
        "REDSHIFT_MCP_TOOLSETS": "explore"
      }
    }
  }
}
```

只提供固定工具，并按某个用户取数：把上面 `env` 里的最后一项换成下面两项。

```json
"REDSHIFT_MCP_TOOLSETS": "examples",
"REDSHIFT_MCP_CALLER_ID": "<user-id>"
```

`REDSHIFT_MCP_CALLER_ID` 是进程级的身份，只适合一人一个进程的本机用法。多人共用的服务需要逐个请求校验身份，见仓库根目录 README 的“没有包含的部分”。

接入后，在客户端里直接用自然语言提问即可，可以用上面“可以拿来试的问题”那张表。

## 前提和验证状态

| 项 | 状态 |
|---|---|
| `call_tools.py --list` | 实际运行过 |
| `call_tools.py` 的调用和失败输出 | 实际运行过，当时数据库登录已过期，得到的是 `setup_required` |
| `strands_agent.py` 的完整链路 | 实际运行过：启动服务、模型选工具、调用、按类别回应。同样是在数据库登录过期的情况下 |
| 两个脚本取到真实数据的情况 | 未运行。服务端同样的工具已由 `scripts/smoke_test.py --examples` 在真实 Redshift 上验证过 |
| 现成客户端的配置 | 未在具体客户端里试过 |

`examples` 工具集依赖 `examples/sql` 里的示例库对象：两个工具都需要 `marts/` 的物化视图，`top_customers_by_cost` 还需要 `security/10` 到 `40` 建的对象和其中的示例用户 `u_east`、`u_south`、`u_multi`。
