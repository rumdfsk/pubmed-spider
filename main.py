import io
import re
import smtplib
import requests
import xml.etree.ElementTree as ET
import time
from datetime import datetime, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders

try:
    import pdfplumber
    _PDF_SUPPORT = True
except ImportError:
    _PDF_SUPPORT = False

# ─── 搜索配置 ────────────────────────────────────────────────
SEARCH_GROUPS = {
    "医学影像": '(("medical image"[TIAB] OR "radiology"[TIAB] OR "pathology"[TIAB] OR "MRI"[TIAB] OR "CT"[TIAB]) AND ("segmentation"[TIAB] OR "detection"[TIAB] OR "classification"[TIAB]) AND ("deep learning"[TIAB] OR "vision transformer"[TIAB]))',
    "临床NLP":  '(("EHR"[TIAB] OR "electronic health record"[TIAB] OR "clinical notes"[TIAB]) AND ("large language model"[TIAB] OR "LLM"[TIAB] OR "BERT"[TIAB]))',
    "临床决策": '(("clinical decision support"[TIAB] OR "risk prediction"[TIAB] OR "prognosis"[TIAB]) AND ("machine learning"[TIAB] OR "deep learning"[TIAB]))',
    "医疗大模型": '(("large language model"[TIAB] OR "LLM"[TIAB] OR "GPT-4"[TIAB] OR "ChatGPT"[TIAB] OR "LLaMA"[TIAB] OR "Llama"[TIAB] OR "Gemini"[TIAB] OR "Med-PaLM"[TIAB] OR "MedPaLM"[TIAB] OR "BioGPT"[TIAB] OR "GatorTron"[TIAB] OR "ClinicalBERT"[TIAB] OR "foundation model"[TIAB]) AND ("medical"[TIAB] OR "clinical"[TIAB] OR "healthcare"[TIAB] OR "diagnosis"[TIAB] OR "radiology"[TIAB] OR "pathology"[TIAB]))',
    "药物/基因组": '(("drug discovery"[TIAB] OR "protein"[TIAB] OR "genomics"[TIAB]) AND ("deep learning"[TIAB] OR "graph neural network"[TIAB]))',
    "脑机接口": '(("EEG"[TIAB] OR "electroencephalograph*"[TIAB] OR "brain-computer interface"[TIAB] OR "BCI"[TIAB] OR "brain machine interface"[TIAB]) AND ("motor imagery"[TIAB] OR "P300"[TIAB] OR "SSVEP"[TIAB] OR "decoding"[TIAB] OR "neural decoding"[TIAB] OR "signal classification"[TIAB]) AND ("deep learning"[TIAB] OR "neural network"[TIAB] OR "transformer"[TIAB] OR "machine learning"[TIAB]))',
    "公共卫生": '(("public health"[TIAB] OR "epidemiology"[TIAB] OR "disease surveillance"[TIAB] OR "outbreak"[TIAB] OR "infectious disease"[TIAB] OR "population health"[TIAB]) AND ("machine learning"[TIAB] OR "deep learning"[TIAB] OR "artificial intelligence"[TIAB] OR "large language model"[TIAB] OR "prediction model"[TIAB]))',
}

DAYS_BACK        = 1
MAX_PER_GROUP    = 10   # 最终每组保留的篇数
FETCH_MULTIPLIER = 4    # 预抓倍数，用于分区过滤后仍有足够结果
MIN_CAS_TIER     = 2    # 只保留中科院升级版 N 区及以上（1=只要1区，2=1+2区）
TOP_N            = 5    # 每日精选篇数（解读仅对这几篇进行）

# ─── 私人配置（从 config.py 导入，不提交到 Git）────────────────
from config import (
    EMAIL_USER, EMAIL_PASSWORD, EMAIL_TO,
    EASYSCHOLAR_KEY, DEEPSEEK_API_KEY, UNPAYWALL_EMAIL,
)

# ─── 邮件配置 ────────────────────────────────────────────────
EMAIL_ENABLED  = True
EMAIL_SMTP     = "smtp.qq.com"   # QQ邮箱；Gmail 改为 smtp.gmail.com
EMAIL_PORT     = 465

# ─── 全文获取配置 ────────────────────────────────────────────
FULLTEXT_MAX_CHARS = 60000       # 送入 DeepSeek 的最大字符数（约 15000 token）

# ─── DeepSeek 配置 ───────────────────────────────────────────
DEEPSEEK_MODEL_FAST = "deepseek-v4-flash"  # 翻译用，速度快成本低
DEEPSEEK_MODEL_PRO  = "deepseek-v4-pro"   # 解读用，推理更强
ENABLE_ANALYSIS  = True   # False 可跳过 AI 解读

ANALYSIS_PROMPT = """你是一位医学 AI 领域的资深研究员，擅长快速阅读英文论文并给出中文解读。

请解读以下论文，分两部分作答，总字数控制在 2000 字以内。
语气严谨，对专业名词适当解释，兼顾非医学专业读者。

输出格式要求：
- 每个小标题单独成行，加粗（如 **问题背景**）
- 每个小标题下写 1-2 段，每段 3-5 句，段落间空一行
- 不要使用编号列表，用自然段落叙述

【第一部分】严格依据论文内容，不编造或推测（共 5 个小标题，每个 1-2 段）：

**问题与价值**：这篇文章解决什么问题？为什么值得解决？

**现有局限与出发点**：前人方法有哪些不足？本文的切入点是什么？

**核心方法**：提出了什么方法或模型？关键设计思路是什么？

**数据与实验**：用了什么数据集？规模如何？评估结果是否有说服力？

**创新与意义**：相比前人工作创新在哪里？对领域有何贡献？

【第二部分】结合领域知识给出独立判断（共 2 个小标题，每个 1-2 段）：

**落地可能性**：方法是否有实际临床应用前景？有哪些现实障碍？

**启发与延伸**：给后续研究什么启发？能否延伸出有价值的新方向或新 idea？

---
标题：{title}

论文摘要或正文：
{abstract}
"""

# ─── 缓存 ────────────────────────────────────────────────────
_journal_cache = {}


# ═══════════════════════════════════════════════════════════════
# easyScholar 期刊信息
# ═══════════════════════════════════════════════════════════════

def _query_easyscholar(name):
    resp = requests.get(
        "https://www.easyscholar.cc/open/getPublicationRank",
        params={"secretKey": EASYSCHOLAR_KEY, "publicationName": name},
        timeout=10,
    ).json()
    return ((resp.get("data") or {}).get("officialRank") or {}).get("all") or {}


def _name_variants(journal_name, iso_abbr=""):
    variants = [journal_name]
    if ". " in journal_name:
        variants.append(journal_name.split(". ", 1)[1])
    if iso_abbr and iso_abbr not in variants:
        variants.append(iso_abbr)
    return variants


def get_journal_info(journal_name, iso_abbr=""):
    if not journal_name:
        return {"if": "N/A", "cas": "N/A"}
    if journal_name in _journal_cache:
        return _journal_cache[journal_name]

    info = {"if": "N/A", "cas": "N/A"}
    try:
        for name in _name_variants(journal_name, iso_abbr):
            rank = _query_easyscholar(name)
            time.sleep(0.3)
            if rank.get("sciif"):
                cas = rank.get("sciUp", "N/A")
                top = rank.get("sciUpTop", "")
                if top and cas != "N/A":
                    cas = f"{cas}（{top}）"
                info = {"if": rank["sciif"], "cas": cas}
                break
    except Exception:
        pass

    _journal_cache[journal_name] = info
    return info


def _cas_zone(cas: str) -> int:
    """提取大类区号（1/2/3/4），用于过滤。无法解析返回 99。"""
    for n in ("1", "2", "3", "4"):
        if f"{n}区" in cas:
            return int(n)
    return 99


def _cas_tier(cas: str) -> int:
    """
    返回细粒度排序分值（越小越优先）：
      1区TOP → 1
      1区    → 2
      2区TOP → 3
      2区    → 4
      其他   → 99
    """
    is_top = "TOP" in cas
    for n, base in (("1", 1), ("2", 3)):
        if f"{n}区" in cas:
            return base if is_top else base + 1
    return 99


def _if_score(if_str: str) -> float:
    """将 IF 字符串转为浮点数，无法解析返回 0。"""
    try:
        return float(if_str)
    except (ValueError, TypeError):
        return 0.0


# ═══════════════════════════════════════════════════════════════
# 筛选 Top N（纯规则，不消耗 token）
# ═══════════════════════════════════════════════════════════════

def pick_top(results: dict, n: int = TOP_N) -> list:
    """
    将所有分组的论文合并，按 中科院分区（升序）、IF（降序）排序，
    取前 n 篇作为精选，每项附带所属分组名。
    """
    all_papers = []
    for group_name, papers in results.items():
        for p in papers:
            all_papers.append({**p, "group": group_name})

    all_papers.sort(key=lambda p: (_cas_tier(p["cas"]), -_if_score(p["if"])))
    return all_papers[:n]


# ═══════════════════════════════════════════════════════════════
# 全文获取
# ═══════════════════════════════════════════════════════════════

def _get_pmc_fulltext(pmid: str) -> str:
    """通过 PMC 获取开放获取全文，返回纯文本，失败返回空字符串。"""
    try:
        # 1. PMID → PMC ID
        link = requests.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
            params={"dbfrom": "pubmed", "db": "pmc", "id": pmid, "retmode": "json"},
            timeout=15,
        ).json()
        time.sleep(0.4)
        ids = (link.get("linksets", [{}])[0]
                   .get("linksetdbs", [{}])[0]
                   .get("links", []))
        if not ids:
            return ""
        pmc_id = str(ids[0])

        # 2. PMC ID → 全文 XML
        xml = requests.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
            params={"db": "pmc", "id": pmc_id, "rettype": "full", "retmode": "xml"},
            timeout=30,
        ).text
        time.sleep(0.4)

        # 3. 提取正文文本（body 段落）
        root = ET.fromstring(xml)
        parts = []
        for elem in root.iter():
            if elem.tag in ("p", "title", "sec") and elem.text:
                parts.append(elem.text.strip())
        return "\n".join(p for p in parts if p)
    except Exception:
        return ""


def _pdf_bytes_to_text(pdf_bytes: bytes) -> str:
    """用 pdfplumber 从 PDF 字节流提取纯文本。"""
    if not _PDF_SUPPORT:
        return ""
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _get_unpaywall_pdf_text(doi: str) -> str:
    """通过 Unpaywall 找到 OA PDF 并提取文本。"""
    if not doi or not _PDF_SUPPORT or UNPAYWALL_EMAIL == "YOUR_EMAIL":
        return ""
    try:
        meta = requests.get(
            f"https://api.unpaywall.org/v2/{doi}",
            params={"email": UNPAYWALL_EMAIL},
            timeout=15,
        ).json()
        pdf_url = (meta.get("best_oa_location") or {}).get("url_for_pdf", "")
        if not pdf_url:
            return ""
        return _pdf_bytes_to_text(requests.get(pdf_url, timeout=30).content)
    except Exception:
        return ""


def _get_arxiv_pdf_text(paper: dict) -> str:
    """
    通过 arXiv 获取 PDF 全文：
    1. 若 DOI 含 arXiv ID（如 10.48550/arXiv.2301.xxxxx）直接使用；
    2. 否则用标题搜索 arXiv API，取最相关结果。
    """
    if not _PDF_SUPPORT:
        return ""
    try:
        arxiv_id = ""

        # 方式一：从 DOI 提取 arXiv ID
        doi = paper.get("doi", "")
        m = re.search(r"arXiv[.:](\d{4}\.\d{4,5})", doi, re.IGNORECASE)
        if m:
            arxiv_id = m.group(1)

        # 方式二：用标题搜索 arXiv
        if not arxiv_id:
            resp = requests.get(
                "http://export.arxiv.org/api/query",
                params={
                    "search_query": f'ti:"{paper["title"]}"',
                    "max_results": 1,
                },
                timeout=15,
            ).text
            time.sleep(0.3)
            root = ET.fromstring(resp)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            entry = root.find("atom:entry", ns)
            if entry is None:
                return ""
            # arXiv ID 在 <id> 里，形如 http://arxiv.org/abs/2301.12345v1
            aid = entry.findtext("atom:id", "", ns)
            m = re.search(r"abs/(.+?)(?:v\d+)?$", aid)
            if not m:
                return ""
            arxiv_id = m.group(1)

        pdf_url   = f"https://arxiv.org/pdf/{arxiv_id}"
        pdf_bytes = requests.get(pdf_url, timeout=30).content
        return _pdf_bytes_to_text(pdf_bytes)
    except Exception:
        return ""


def _get_biorxiv_pdf_text(paper: dict) -> str:
    """
    通过已发表 DOI 反查 bioRxiv / medRxiv 预印本，下载 PDF 提取文本。
    优先 medRxiv（医学方向），再试 bioRxiv。
    """
    if not _PDF_SUPPORT:
        return ""
    doi = paper.get("doi", "")
    if not doi:
        return ""

    for server in ("medrxiv", "biorxiv"):
        try:
            resp = requests.get(
                f"https://api.biorxiv.org/pubs/{server}/{doi}/json",
                timeout=15,
            ).json()
            collection = resp.get("collection", [])
            if not collection:
                continue

            preprint_doi = collection[0].get("preprint_doi", "")
            if not preprint_doi:
                continue

            # 尝试不带版本号（自动跳转到最新版），失败则加 v1
            for pdf_url in (
                f"https://www.{server}.org/content/{preprint_doi}.full.pdf",
                f"https://www.{server}.org/content/{preprint_doi}v1.full.pdf",
            ):
                try:
                    pdf_bytes = requests.get(pdf_url, timeout=30).content
                    text = _pdf_bytes_to_text(pdf_bytes)
                    if text:
                        return text
                except Exception:
                    continue
        except Exception:
            continue
    return ""


def get_fulltext(paper: dict) -> tuple:
    """
    依次尝试 PMC → Unpaywall → bioRxiv/medRxiv → arXiv → 摘要兜底。
    返回 (text, source)。
    """
    text = _get_pmc_fulltext(paper["pmid"])
    if text:
        return text[:FULLTEXT_MAX_CHARS], "PMC 全文"
    print(f"    · PMC：未收录")

    doi = paper.get("doi", "")
    if not doi:
        print(f"    · Unpaywall：跳过（无 DOI）")
    else:
        text = _get_unpaywall_pdf_text(doi)
        if text:
            return text[:FULLTEXT_MAX_CHARS], "Unpaywall OA PDF"
        print(f"    · Unpaywall：无 OA 版本")

    text = _get_biorxiv_pdf_text(paper)
    if text:
        return text[:FULLTEXT_MAX_CHARS], "medRxiv/bioRxiv 预印本"
    print(f"    · medRxiv/bioRxiv：无预印本")

    text = _get_arxiv_pdf_text(paper)
    if text:
        return text[:FULLTEXT_MAX_CHARS], "arXiv 预印本"
    print(f"    · arXiv：未找到预印本")

    return paper["abstract"], "摘要（未找到全文）"


# ═══════════════════════════════════════════════════════════════
# DeepSeek 批量标题翻译（全部论文，一次调用）
# ═══════════════════════════════════════════════════════════════

def translate_titles(results: dict) -> dict:
    """
    收集所有论文标题，一次 API 调用批量翻译，返回 {pmid: title_zh}。
    若未配置 key 或调用失败，返回空 dict（不影响主流程）。
    """
    if DEEPSEEK_API_KEY == "YOUR_DEEPSEEK_API_KEY":
        return {}

    # 收集所有 (pmid, title)，保持顺序
    items = []
    for papers in results.values():
        for p in papers:
            items.append((p["pmid"], p["title"], p["abstract"]))

    if not items:
        return {}

    print(f"\n批量翻译 {len(items)} 篇论文标题和摘要（1 次 API 调用）...")

    numbered = "\n\n".join(
        f"[{i}]\n标题：{title}\n摘要：{abstract}"
        for i, (_, title, abstract) in enumerate(items, 1)
    )
    prompt = (
        "请将以下英文论文的标题和摘要逐一翻译成中文，要求学术准确、流畅自然。\n"
        "严格按如下格式逐条返回，不要输出任何其他内容：\n"
        "[1]\n标题：译文\n摘要：译文\n\n[2]\n标题：译文\n摘要：译文\n\n...\n\n"
        f"{numbered}"
    )

    try:
        resp = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": DEEPSEEK_MODEL_FAST,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.1,
                "max_tokens": 8192,
            },
            timeout=180,
        ).json()
        raw = resp["choices"][0]["message"]["content"].strip()
    except Exception as e:
        print(f"  ⚠️ 翻译失败：{e}")
        return {}

    # 解析 [N] 块，每块含"标题："和"摘要："两行
    translations = {}
    for block in re.split(r"\[(\d+)\]", raw)[1:]:  # 奇数位为编号，偶数位为内容
        pass
    # 用更稳健的方式解析
    blocks = re.split(r"\[(\d+)\]\s*", raw)
    # blocks = ['', '1', '内容1', '2', '内容2', ...]
    i = 1
    while i + 1 < len(blocks):
        idx_str = blocks[i].strip()
        content  = blocks[i + 1]
        i += 2
        try:
            idx = int(idx_str) - 1
            if not (0 <= idx < len(items)):
                continue
            pmid = items[idx][0]
            title_m = re.search(r"标题[：:]\s*(.+)", content)
            abst_m  = re.search(r"摘要[：:]\s*([\s\S]+?)(?=\n\n|\Z)", content)
            translations[pmid] = {
                "title_zh": title_m.group(1).strip() if title_m else "",
                "abstract_zh": abst_m.group(1).strip() if abst_m else "",
            }
        except Exception:
            continue

    print(f"  成功翻译 {len(translations)}/{len(items)} 篇")
    return translations


# ═══════════════════════════════════════════════════════════════
# DeepSeek 论文解读（仅对精选篇执行）
# ═══════════════════════════════════════════════════════════════

def analyze_paper(paper: dict) -> str:
    """获取全文后调用 DeepSeek 生成结构化中文解读。"""
    if DEEPSEEK_API_KEY == "YOUR_DEEPSEEK_API_KEY":
        return "⚠️ 未配置 DEEPSEEK_API_KEY，跳过解读。"

    content, source = get_fulltext(paper)
    print(f"    📄 内容来源：{source}（{len(content)} 字符）")

    try:
        resp = requests.post(
            "https://api.deepseek.com/chat/completions",
            headers={
                "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                "Content-Type": "application/json",
            },
            json={
                "model": DEEPSEEK_MODEL_PRO,
                "messages": [{"role": "user", "content": ANALYSIS_PROMPT.format(
                    title=paper["title"],
                    abstract=content,   # 全文或摘要统一从这里传入
                )}],
                "temperature": 0.3,
                "max_tokens": 4096,
            },
            timeout=120,
        ).json()
        result = resp["choices"][0]["message"]["content"].strip()
        return f"> 📄 解读依据：{source}\n\n{result}"
    except Exception as e:
        return f"⚠️ 解读失败：{e}"


def analyze_top(top_papers: list) -> dict:
    """对精选论文逐篇解读，返回 {pmid: analysis_text}。"""
    if not ENABLE_ANALYSIS:
        return {}

    print(f"\n开始 AI 解读精选 {len(top_papers)} 篇（模型：{DEEPSEEK_MODEL_PRO}）...")
    analyses = {}
    for i, paper in enumerate(top_papers, 1):
        print(f"  [{i}/{len(top_papers)}] {paper['title'][:60]}...")
        analyses[paper["pmid"]] = analyze_paper(paper)
    return analyses


# ═══════════════════════════════════════════════════════════════
# PubMed 抓取
# ═══════════════════════════════════════════════════════════════

def fetch_group(group_name, query, days_back=DAYS_BACK, max_results=MAX_PER_GROUP):
    today = datetime.now().strftime("%Y/%m/%d")
    start = (datetime.now() - timedelta(days=days_back)).strftime("%Y/%m/%d")

    resp = requests.get(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
        params={
            "db": "pubmed",
            "term": f"({query}) AND ({start}[PDAT]:{today}[PDAT])",
            "retmax": max_results * FETCH_MULTIPLIER,
            "retmode": "json",
            "sort": "relevance",
        },
        timeout=30,
    ).json()
    time.sleep(0.4)

    ids   = resp["esearchresult"]["idlist"]
    total = resp["esearchresult"]["count"]
    print(f"  [{group_name}] 共 {total} 篇，候选 {len(ids)} 篇")

    if not ids:
        return []

    xml_data = requests.get(
        "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
        params={"db": "pubmed", "id": ",".join(ids), "rettype": "abstract", "retmode": "xml"},
        timeout=30,
    ).text
    time.sleep(0.4)
    root = ET.fromstring(xml_data)

    papers = []
    for article in root.findall(".//PubmedArticle"):
        try:
            title    = article.findtext(".//ArticleTitle", "No title")
            # 结构化摘要有多个 <AbstractText Label="BACKGROUND"> 等节点，需全部拼接
            abstract_parts = []
            for node in article.findall(".//AbstractText"):
                label = node.get("Label", "")
                # itertext() 递归拼接所有子标签（sub/sup/italic等）内的文本
                text  = "".join(node.itertext()).strip()
                if text:
                    abstract_parts.append(f"{label}: {text}" if label else text)
            abstract = "\n".join(abstract_parts) or "No abstract"
            pmid     = article.findtext(".//PMID", "")
            journal  = article.findtext(".//Journal/Title", "")
            iso_abbr = article.findtext(".//ISOAbbreviation", "")
            doi      = next(
                (e.text for e in article.findall(".//ELocationID")
                 if e.get("EIdType") == "doi"),
                "",
            )

            authors = []
            for author in article.findall(".//Author")[:3]:
                last  = author.findtext("LastName", "")
                first = author.findtext("ForeName", "")
                if last:
                    authors.append(f"{last} {first}")
            author_str = ", ".join(authors) + (" et al." if len(authors) >= 3 else "")

            jinfo = get_journal_info(journal, iso_abbr)
            papers.append({
                "pmid": pmid, "title": title, "authors": author_str,
                "journal": journal, "if": jinfo["if"], "cas": jinfo["cas"],
                "abstract": abstract, "doi": doi,
                "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
            })
        except Exception:
            continue

    filtered = [p for p in papers if _cas_zone(p["cas"]) <= MIN_CAS_TIER]
    kept = filtered[:max_results]
    print(f"  [{group_name}] 分区过滤后 {len(filtered)} 篇，保留 {len(kept)} 篇")
    return kept


def fetch_all_groups():
    results  = {}
    seen_ids = set()   # 跨分组去重，同一篇只保留在最先命中的分组
    for group_name, query in SEARCH_GROUPS.items():
        papers = fetch_group(group_name, query)
        unique = []
        for p in papers:
            if p["pmid"] not in seen_ids:
                seen_ids.add(p["pmid"])
                unique.append(p)
        dup_count = len(papers) - len(unique)
        if dup_count:
            print(f"  [{group_name}] 跨组去重 {dup_count} 篇")
        results[group_name] = unique
    return results


# ═══════════════════════════════════════════════════════════════
# 输出
# ═══════════════════════════════════════════════════════════════

def save_markdown(results: dict, top_papers: list, analyses: dict, translations: dict):
    total    = sum(len(v) for v in results.values())
    date_str = datetime.now().strftime("%Y-%m-%d")
    filename = f"pubmed_{date_str}.md"
    top_pmids = {p["pmid"] for p in top_papers}

    def tr(pmid, key):
        return (translations.get(pmid) or {}).get(key, "")

    lines = []
    lines.append(f"# PubMed 论文日报 · {date_str}\n")
    lines.append(f"> 最近 {DAYS_BACK} 天 · 共收录 {total} 篇 · 精选 {len(top_papers)} 篇已解读\n")

    # ── 今日精选（含中文标题、中文摘要 + AI 解读）──
    lines.append(f"\n## ⭐ 今日精选 Top {len(top_papers)}\n")
    lines.append(f"> 排序规则：1区TOP → 1区 → 2区TOP → 2区，同级按 IF 降序\n")
    for i, p in enumerate(top_papers, 1):
        title_zh = tr(p["pmid"], "title_zh")
        abst_zh  = tr(p["pmid"], "abstract_zh")
        heading  = f"{p['title']}\n\n  > {title_zh}" if title_zh else p["title"]
        lines.append(f"### {i}. {heading}\n")
        lines.append(f"- **分组**：{p['group']}")
        lines.append(f"- **作者**：{p['authors']}")
        lines.append(f"- **期刊**：{p['journal']}　**IF**：{p['if']}　**中科院分区**：{p['cas']}")
        lines.append(f"- **链接**：{p['url']}")
        lines.append(f"- **摘要（原文）**：{p['abstract']}")
        if abst_zh:
            lines.append(f"- **摘要（译文）**：{abst_zh}")
        lines.append("")
        if p["pmid"] in analyses:
            lines.append(f"#### 🤖 AI 解读\n")
            lines.append(analyses[p["pmid"]])
            lines.append("")

    # ── 全部论文（按分组列出，精选篇标注）──
    lines.append(f"\n---\n\n## 📋 全部论文（共 {total} 篇）\n")
    for group_name, papers in results.items():
        lines.append(f"\n### {group_name}（{len(papers)} 篇）\n")
        for p in papers:
            star     = " ⭐" if p["pmid"] in top_pmids else ""
            title_zh = tr(p["pmid"], "title_zh")
            abst_zh  = tr(p["pmid"], "abstract_zh")
            lines.append(f"- **{p['title']}**{star}")
            if title_zh:
                lines.append(f"  **{title_zh}**")
            lines.append(f"  - 期刊：{p['journal']}　IF：{p['if']}　分区：{p['cas']}")
            lines.append(f"  - 作者：{p['authors']}")
            lines.append(f"  - {p['url']}")
            if abst_zh:
                lines.append(f"  - 摘要：{abst_zh}")
            lines.append("")

    content = "\n".join(lines)
    with open(filename, "w", encoding="utf-8") as f:
        f.write(content)
    print(f"\n已保存至 {filename}")
    return filename, content


# ═══════════════════════════════════════════════════════════════
# 邮件发送
# ═══════════════════════════════════════════════════════════════

def _md_to_html(md: str) -> str:
    """将 Markdown 转为简单 HTML，满足邮件阅读需求。"""
    lines = md.split("\n")
    html  = []
    in_ul = False

    for line in lines:
        # 水平线
        if re.match(r"^---+$", line.strip()):
            if in_ul: html.append("</ul>"); in_ul = False
            html.append("<hr>"); continue
        # 标题
        if line.startswith("#### "):
            if in_ul: html.append("</ul>"); in_ul = False
            html.append(f"<h4>{line[5:].strip()}</h4>"); continue
        if line.startswith("### "):
            if in_ul: html.append("</ul>"); in_ul = False
            html.append(f"<h3>{line[4:].strip()}</h3>"); continue
        if line.startswith("## "):
            if in_ul: html.append("</ul>"); in_ul = False
            html.append(f"<h2>{line[3:].strip()}</h2>"); continue
        if line.startswith("# "):
            if in_ul: html.append("</ul>"); in_ul = False
            html.append(f"<h1>{line[2:].strip()}</h1>"); continue
        # 引用块
        if line.startswith("> "):
            if in_ul: html.append("</ul>"); in_ul = False
            html.append(f'<blockquote>{line[2:].strip()}</blockquote>'); continue
        # 列表项
        if re.match(r"^[\-\*] ", line):
            if not in_ul: html.append("<ul>"); in_ul = True
            html.append(f"<li>{line[2:].strip()}</li>"); continue
        # 缩进列表项（二级）
        if re.match(r"^  - ", line):
            html.append(f"<li style='margin-left:20px'>{line[4:].strip()}</li>"); continue
        # 空行
        if not line.strip():
            if in_ul: html.append("</ul>"); in_ul = False
            html.append("<br>"); continue
        # 普通段落
        if in_ul: html.append("</ul>"); in_ul = False
        html.append(f"<p>{line}</p>")

    if in_ul:
        html.append("</ul>")

    body = "\n".join(html)
    # 行内样式：**bold**、链接
    body = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", body)
    body = re.sub(r"(https?://[^\s<\"]+)", r'<a href="\1">\1</a>', body)

    return f"""
    <html><body style="font-family:Arial,sans-serif;max-width:860px;margin:auto;
                        color:#222;line-height:1.7;padding:20px">
    <style>
      h1{{color:#1a1a2e;border-bottom:2px solid #4a90d9;padding-bottom:6px}}
      h2{{color:#2c3e7a;margin-top:30px}}
      h3{{color:#34495e}}
      h4{{color:#555}}
      blockquote{{background:#f0f4ff;border-left:4px solid #4a90d9;
                  padding:8px 14px;margin:8px 0;border-radius:4px}}
      hr{{border:none;border-top:1px solid #ddd;margin:24px 0}}
      a{{color:#4a90d9}}
      li{{margin:4px 0}}
    </style>
    {body}
    </body></html>
    """


def send_email(filename: str, md_content: str, total: int, top_n: int):
    """将日报以 HTML 正文 + md 附件的形式发送邮件。"""
    if not EMAIL_ENABLED:
        return
    if EMAIL_USER == "YOUR_EMAIL":
        print("⚠️ 未配置邮件，跳过发送。")
        return

    date_str = datetime.now().strftime("%Y-%m-%d")
    subject  = f"📄 PubMed 论文日报 · {date_str}（共{total}篇 · 精选{top_n}篇）"

    msg = MIMEMultipart("mixed")
    msg["From"]    = EMAIL_USER
    msg["To"]      = ", ".join(EMAIL_TO)
    msg["Subject"] = subject

    # HTML 正文
    msg.attach(MIMEText(_md_to_html(md_content), "html", "utf-8"))

    # Markdown 附件
    att = MIMEBase("application", "octet-stream")
    att.set_payload(md_content.encode("utf-8"))
    encoders.encode_base64(att)
    att.add_header("Content-Disposition", "attachment", filename=filename)
    msg.attach(att)

    try:
        with smtplib.SMTP_SSL(EMAIL_SMTP, EMAIL_PORT) as server:
            server.login(EMAIL_USER, EMAIL_PASSWORD)
            server.sendmail(EMAIL_USER, EMAIL_TO, msg.as_string())
        print(f"✉️  邮件已发送至 {EMAIL_TO}")
    except Exception as e:
        print(f"⚠️  邮件发送失败：{e}")


# ═══════════════════════════════════════════════════════════════
# 入口
# ═══════════════════════════════════════════════════════════════

if __name__ == "__main__":
    print(f"开始抓取最近 {DAYS_BACK} 天的论文，每组最多 {MAX_PER_GROUP} 篇...\n")

    results      = fetch_all_groups()
    top_papers   = pick_top(results, n=TOP_N)
    translations = translate_titles(results)       # 全部论文标题+摘要批量翻译（1次调用）
    analyses     = analyze_top(top_papers)         # 仅精选5篇深度解读

    total = sum(len(v) for v in results.values())
    print(f"\n共收录 {total} 篇，精选 Top {TOP_N}：")
    for i, p in enumerate(top_papers, 1):
        zh = (translations.get(p["pmid"]) or {}).get("title_zh", "")
        print(f"  {i}. [{p['cas']} | IF {p['if']}] {p['title'][:50]}...")
        if zh:
            print(f"       {zh}")

    filename, md_content = save_markdown(results, top_papers, analyses, translations)
    send_email(filename, md_content, total, len(top_papers))
