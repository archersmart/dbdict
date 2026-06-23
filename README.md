# dbdict 通用数据字典快速查询

将任意数据库的元数据采集到 SQLite，支持多维度查询、中文模糊搜索和 AI 问答。

## 配置文件

编辑 `dbdict.yaml`，把所有数据源连接信息存下来，以后一条命令即可同步：

```yaml
# 数据字典默认输出文件
database: data_dictionary.db

# AI 配置（供 ask 命令使用）
ai:
  provider: openai
  api_key: ${DBDICT_AI_API_KEY}   # 支持环境变量，不硬编码密码
  model: gpt-4o

# 数据源定义
sources:
  - name: 金蝶ERP
    type: mysql
    host: 192.168.1.10
    port: 3306
    database: kingdee
    user: root
    password: ${KINGDEE_DB_PASSWORD}

  - name: PG业务库
    type: postgresql
    host: 192.168.1.11
    port: 5432
    database: myapp
    schema: public
    user: pg
    password: ${PG_DB_PASSWORD}

  - name: 本地SQLite
    type: sqlite
    source: /path/to/your.db

  - name: PDM模型
    type: pdm
    source: /path/to/pdm/files
```

密码用 `${环境变量名}` 引用，避免明文存储。需要安装 PyYAML：

```powershell
pip install pyyaml
```

## 同步数据库元数据

### 方式一：用配置文件（推荐）

```powershell
# 同步指定数据源
py -m dbdict collect --config dbdict.yaml --source-name 金蝶ERP

# 同步所有数据源
py -m dbdict collect --config dbdict.yaml --all
```

### 方式二：手动指定参数

#### 从 MySQL 采集

先装驱动：

```powershell
pip install pymysql
```

然后采集：

```powershell
py -m dbdict collect --type mysql --host 192.168.1.10 --port 3306 --database kingdee --user root --password xxx --name "金蝶ERP" --db data_dictionary.db
```

#### 从 PostgreSQL 采集

先装驱动：

```powershell
pip install psycopg2-binary
```

然后采集：

```powershell
py -m dbdict collect --type postgresql --host 192.168.1.11 --port 5432 --database myapp --schema public --user pg --password xxx --name "PG业务库" --db data_dictionary.db
```

#### 从 SQLite 采集

无需额外依赖：

```powershell
py -m dbdict collect --type sqlite --source app.db --name "本地库" --db data_dictionary.db
```

#### 从 PDM 文件采集

无需额外依赖：

```powershell
py -m dbdict collect --type pdm --source ./ --name "金蝶ERP" --db data_dictionary.db
```

脚本会扫描目录下所有 `.pdm` 文件，写入：

- 表信息
- 字段信息
- 主键
- 索引
- 外键关系
- 查询用搜索索引

### 多源合并和重新同步

可以多次采集不同数据库到同一个文件：

```powershell
py -m dbdict collect --type mysql --host 10.0.0.1 --database erp --user root --password xxx --name "ERP库" --db data_dictionary.db
py -m dbdict collect --type mysql --host 10.0.0.2 --database wms --user root --password xxx --name "WMS库" --db data_dictionary.db
```

查询时自动跨源检索。重新同步只需再跑一遍同一命令。

## 查看统计

```powershell
py -m dbdict query --stats --config dbdict.yaml
```

## 查看数据来源

```powershell
py -m dbdict query --sources --config dbdict.yaml
```

会列出所有采集过的数据源、类型、表数、字段数。

## 按关键词搜索

可搜索表名、字段名、中文名、注释：

```powershell
py -m dbdict query 物料 --config dbdict.yaml
py -m dbdict query 员工 --config dbdict.yaml
py -m dbdict query FNUMBER --config dbdict.yaml
```

限制输出条数：

```powershell
py -m dbdict query 物料 --limit 20 --config dbdict.yaml
```

## 查某张表的字段

```powershell
py -m dbdict query --table T_BD_MATERIAL --config dbdict.yaml
py -m dbdict query --table T_BD_STAFF --config dbdict.yaml
```

会显示：

- 来源数据源
- 字段顺序
- 字段 SQL 名
- 字段中文名
- 数据类型
- 是否允许空
- 是否主键
- 是否外键
- 注释

## 反查字段在哪些表里

```powershell
py -m dbdict query --column FNUMBER --config dbdict.yaml
py -m dbdict query --column FCREATEORGID --config dbdict.yaml
py -m dbdict query --column 编码 --config dbdict.yaml
```

## 查询外键关系

```powershell
py -m dbdict query --relations T_BD_STAFF --config dbdict.yaml
py -m dbdict query --relations T_BD_MATERIAL --config dbdict.yaml
```

## 输出 JSON

如果后续要接网页或其他程序，可以用 JSON：

```powershell
py -m dbdict query --column FNUMBER --json --config dbdict.yaml
py -m dbdict query --table T_BD_MATERIAL --json --config dbdict.yaml
```

## AI 自然语言问答

### 配置

在 `dbdict.yaml` 中配置 AI，或设置环境变量（任选一种 AI 提供商）：

```powershell
# OpenAI 或兼容 API
set DBDICT_AI_PROVIDER=openai
set DBDICT_AI_API_KEY=sk-xxx
set DBDICT_AI_MODEL=gpt-4o
set DBDICT_AI_BASE_URL=https://...     # 可选，自定义 API 地址

# 或 Anthropic Claude
set DBDICT_AI_PROVIDER=anthropic
set DBDICT_AI_API_KEY=sk-ant-xxx
set DBDICT_AI_MODEL=claude-sonnet-4-6-20250514
```

流式输出需安装 httpx（否则自动降级为非流式）：

```powershell
pip install httpx
```

### 提问

```powershell
py -m dbdict ask "数据库里有哪些和物料相关的表？" --config dbdict.yaml
py -m dbdict ask "T_BD_MATERIAL 表的结构是什么？" --config dbdict.yaml
py -m dbdict ask "物料编码字段在哪些表里出现？" --config dbdict.yaml
```

AI 会根据数据字典自动检索相关表、字段、关系，然后用自然语言回答。

### 仅输出上下文（手动发 AI）

不想配置 API Key？可以用 `--context-only` 把数据字典上下文输出出来，手动复制给任何 AI：

```powershell
py -m dbdict ask "物料" --context-only --config dbdict.yaml
```

把输出复制到 ChatGPT、Claude、通义千问等对话框即可。

### 命令行直接传参

```powershell
py -m dbdict ask "有哪些表" --api-key sk-xxx --config dbdict.yaml
py -m dbdict ask "有哪些表" --provider anthropic --api-key sk-ant-xxx --config dbdict.yaml
```

## Claude Code Skill

在 Claude Code 中可以直接用 Skill 触发：

- `/dbdict-sync` — 同步数据库元数据
- `/dbdict-query` — 查询数据字典

示例：

```
> 同步金蝶ERP的数据库
> 数据库里有哪些和物料相关的表？
> FNUMBER 字段在哪些表里出现？
```

Claude 会自动调用对应 Skill 执行。

## 直接用 SQL 查询

`data_dictionary.db` 是标准 SQLite 文件，可以用任意 SQLite 工具打开。

常用表：

- `data_sources`：数据来源（MySQL/PG/SQLite/PDM）
- `tables`：表
- `columns`：字段
- `table_keys` / `key_columns`：主键和键字段
- `indexes` / `index_columns`：索引
- `relations`：外键关系
- `search_index`：搜索索引

示例：查字段在哪些表中出现：

```sql
SELECT
  ds.source_name,
  t.table_code,
  t.table_name,
  c.column_code,
  c.column_name,
  c.data_type,
  c.comment
FROM columns c
JOIN tables t ON t.id = c.table_id
JOIN data_sources ds ON ds.id = t.source_id
WHERE c.column_code LIKE '%FNUMBER%'
   OR c.column_name LIKE '%编码%'
   OR c.comment LIKE '%编码%'
ORDER BY ds.source_name, t.table_code, c.ordinal;
```

示例：查某个数据源的所有表：

```sql
SELECT table_code, table_name, comment
FROM tables
WHERE source_id = (SELECT id FROM data_sources WHERE source_name = '金蝶ERP')
ORDER BY table_code;
```
