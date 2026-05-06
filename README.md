# PubMed Spider

每日自动抓取 PubMed 最新论文，按中科院分区和 IF 筛选，AI 翻译摘要并深度解读，结果发送到邮箱。

## 功能

- 按研究方向（医学影像、临床 NLP、临床决策、医疗大模型、药物/基因组、脑机接口、公共卫生）分组搜索
- 自动获取期刊 IF 和中科院升级版分区，只保留 1 区 / 2 区论文
- 跨组去重，按分区 + IF 排序，每日精选 Top 5
- DeepSeek-v4-flash 批量翻译标题和摘要
- 尝试从 PMC / Unpaywall / bioRxiv / medRxiv / arXiv 获取全文 PDF，送入 DeepSeek-v4-pro 深度解读
- 结果保存为 Markdown，并以 HTML 格式发送到邮箱

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

> `pdfplumber` 为可选依赖，不安装时自动降级为摘要解读。

### 2. 配置

复制配置文件并填入真实值：

```bash
cp config.example.py config.py
```

编辑 `config.py`：

```python
EMAIL_USER     = "your@qq.com"        # 发件邮箱
EMAIL_PASSWORD = "your_auth_code"     # QQ 邮箱授权码（非登录密码）
EMAIL_TO       = ["your@qq.com"]      # 收件人列表

EASYSCHOLAR_KEY  = "..."   # https://www.easyscholar.cc
DEEPSEEK_API_KEY = "..."   # https://platform.deepseek.com
UNPAYWALL_EMAIL  = "..."   # 任意有效邮箱，用于 Unpaywall 免费 API
```

### 3. 运行

```bash
python main.py
```

结果保存为 `pubmed_YYYY-MM-DD.md`，同时发送邮件。

## 服务器定时运行

```bash
# 每天早上 8 点运行（crontab）
crontab -e
# 添加：
0 8 * * * /root/miniconda3/envs/pubmedspider/bin/python /path/to/pubmed-spider/main.py >> /path/to/pubmed-spider/run.log 2>&1
```

## 主要配置项（main.py 顶部）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `DAYS_BACK` | 1 | 抓取最近几天的论文 |
| `MAX_PER_GROUP` | 10 | 每个方向最终保留篇数 |
| `MIN_CAS_TIER` | 2 | 最低分区（1=仅1区，2=1+2区） |
| `TOP_N` | 5 | 每日精选篇数（AI 解读仅对这几篇） |
| `ENABLE_ANALYSIS` | True | 是否启用 AI 深度解读 |

## 依赖

- [easyScholar](https://www.easyscholar.cc) — 期刊 IF 和中科院分区查询
- [DeepSeek](https://platform.deepseek.com) — 论文翻译与解读
- [Unpaywall](https://unpaywall.org) — 开放获取全文
- PubMed E-utilities — 论文检索
