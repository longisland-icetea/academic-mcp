# academic-mcp 附录（Supplementary Material）抓取缺口报告

> 由另一个会话（重点研发申报书文献库，2026-12-06 22:5x）产生，用于修复 SM 发现/缓存逻辑。
> 复现范围：真实批次 **106 篇**（物态调控重点研发申报书的参考文献，Nature/Science/PRL/ACS/Adv. Mater./IOP/AIP 混合）。

## 1. 结果概览

| 指标 | 数值 |
|---|---|
| 批次总数 | 106 篇 |
| 拿到 SM | **64 篇**（70 个文件，358 MB） |
| 没拿到 | **42 篇**（41 篇 `status: none`，1 篇无索引） |
| 按出版社（缺口） | *Nature* 17、*ACS* 5、IOP 4、*Science* 3、NSR 2、PRL/PRX 2、AIP 2、*Nat. Mater./Nat. Phys./Nat. Nanotechnol.* 各 1、arXiv 1、其他 3 |

调用方式：`get_paper`（经 agent preset 的 `academic_import_papers`，`distill:false`）——正文命中 md 缓存，
只触发新的附录步骤。每批 10 篇；同批内服务端并发处理。

**关键事实：失败不是"这些论文没有附录"。** 例如 `10.1038/s41586-023-06289-w`（Cai et al., Nature 622, 63）、
`10.1038/s41586-022-04520-8`、`10.1038/s41586-024-08116-2` 都有正式 SI；同一批里
`10.1038/s41586-020-2092-4`、`10.1038/s41563-019-0296-5`、`10.1038/s41467-*` 等却能正常拿到
（来源标注 `landing-page`），说明差异不在"有没有"，而在**文章页怎么被读到**。

## 2. 症状与证据

### 2.1 `status: none` 且 `notes` 为空、耗时为毫秒级

`/home/cxxiao/.local/state/academic-mcp/server.log`：

```
22:03:27.877 supplement discovery for 10.1038/s41586-022-04520-8: 0 link(s) from nothing
22:03:27.877 supplement: none for 10.1038/s41586-022-04520-8
22:03:27.906 supplement discovery for 10.1038/s41586-022-04548-w: 1 link(s) from landing-page
22:03:27.933 supplement discovery for 10.1038/s41586-023-06791-1: 1 link(s) from landing-page
22:03:27.950 supplement discovery for 10.1038/s41467-025-59006-8: 1 link(s) from landing-page
```

同一毫秒级窗口内，一篇 0 链接、三篇 1 链接——**都只花 3–25 ms**，即都来自 HTTP 响应缓存。
索引里 `sources: []`、`notes: []`（`/home/cxxiao/data/academic/supp/10.1038_s41586-022-04520-8/index.json`），
说明：拿到了一份 html、`links_from_html()` 没找到 SI 链接，于是**没有任何 note 可看**就被判为"本文没有附录"。

### 2.2 浏览器兜底没有触发

`supplement.discover()` 第 3、4 步的判定是：

```python
html, err = await _get_html(url)
if html:
    found.page_read = True
    found.confident = len(html) > 20000
    found.article_url = ...
    absorb(links_from_html(html, url), "landing-page", url)
    break
found.notes.append(f"{url[:80]}: {err}")
if any(cue in err.lower() for cue in _REFUSED):
    refused = True
...
if not found.links and refused and ...:   # ← 浏览器兜底
```

即：**只有 `_get_html` 报错（err 命中 `_REFUSED`）才置 `refused`，才会进浏览器分支**。
而 publisher 对非订阅访问常见的返回是 **HTTP 200 的 Cloudflare/consent 壳**（不是错误），
`html` 非空 → `refused` 永远为 False → 浏览器兜底被跳过 → 0 链接 → `none`。
代码里已经有 `_looks_like_challenge(html)`，但**在这条判定链上没有用上**。

### 2.3 `none` 一旦落盘就永不重试，且重跑拿到的是同一份旧页面

```python
def _needs_retry(result):          # supplement.py:1167
    return result.status == "partial" and result.downloaded == 0
```

`none` 不在重试范围；`ensure()` 命中缓存索引后直接返回。实测：删掉某篇的 `index.json` 再调一次，
`supplement discovery ... 0 link(s) from nothing` 仍然**毫秒级返回**（HTTP 层还留着上次的页面），
所以"重跑"并不能自救——必须先破除 HTTP 缓存或 force。

### 2.4 一个反例：ACS 走通了浏览器，但页面确实"看不见"附录

`/home/cxxiao/data/academic/supp/10.1021_acsnano.6c08364/index.json` 的 notes：

```
pubs.acs.org/doi/10.1021/acsnano.6c08364: access denied (paywalled)
doi.org/10.1021/acsnano.6c08364: access denied (paywalled)
rendered the article page in the browser: neither the DOM nor the server HTML lists supplementary links
```

说明 ACS 的 SI 区块是**登录后才渲染**的，浏览器在未授权会话里看不到；此类需要"已知 SI URL 模板"兜底，
或接受失败但必须写进 notes。

### 2.5 0.1 的边角：`10.1126/science.ado6038` 反复调用后仍无 `index.json`

目录都没建成 / 或建了但没写索引（早前统计里 `no-index: 1`）。怀疑 `ensure()` 内抛异常被上层吞掉，
或 `supp_budget` 到期时留下半成品。这一条应能单独定位（日志里该 DOI 附近无 `supplement:` 行）。

## 3. 建议修复（按收益排序）

1. **把"200 但不是文章页"判定为 refuse**：`discover()` 第 3 步拿到 html 后先 `_looks_like_challenge(html)`，
   为真则 `refused = True` 并 `continue`（不要 `break`），让第 4 步浏览器兜底真正跑起来；
   或等价地：`if not found.confident: refused = True`。
2. **`confident=False` 时不要落 `none`**：落 `unresolved`（或不写索引），否则一次坏页面就把答案冻结。
3. **让 force 穿透两层缓存**：`ACADEMIC_SUPP` 的文章页 GET 加 `Cache-Control: no-cache`/短 TTL；
   `ensure(force=True)` 时跳过 HTTP 缓存。—— 否则 2.3 的现象会让任何重跑都无效。
4. **暴露 `fetch_paper_supplements(doi, force=True)` 到 agent 工具层**
   （`~/.dsh/.agent-presets/academic/plugins/academic-tools.mjs` 目前只注册了 10 个工具，没有它），
   批量补抓时不必重跑 `import_papers`。
5. **补几条 publisher 直连模板**（不依赖页面渲染）：
   - Nature 系：`https://static-content.springer.com/esm/art%3A<DOI>/MediaObjects/*_MOESM1_ESM.pdf`（可用 HEAD/逐一探测）
   - Science：`https://www.science.org/doi/suppl/<DOI>/suppl_file/<doi>_sm.pdf`
   - ACS：`https://pubs.acs.org/doi/suppl/<DOI>/suppl_file/<first-page>_si_...`
   - APS 已有 `aps-supplemental` 路子（本批 3/4 成功），可作范式。
6. **失败必须带 notes**：`status: none` 且 `notes==[]` 是最坏的可观测性——修复者无法判断是"真没有"还是"没读到"。

## 4. 验收标准（建议）

把下面 42 个 DOI 原样重跑（10 个一批），修好的判据：

- Nature/Science/ACS 的缺口成功率 ≥ 60%（本批 17 篇 Nature 里至少 10 篇应拿到 `MOESM1_ESM.pdf` 一类文件）；
- **不允许**再出现 `status: none` + `notes: []` 的组合：要么拿到文件，要么 notes 说明原因；
- `force` 重跑不依赖人工删 `index.json`；
- `10.1126/science.ado6038` 要么落 `ok`，要么落带 notes 的失败态。

## 5. 复现清单（42 条，按出版社）

```
Nature (17)
  10.1038/s41586-023-06289-w   Cai2023        Signatures of FQAH states in twisted MoTe2
  10.1038/s41586-023-06536-0   Park2023       Observation of fractionally quantized AHE
  10.1038/s41586-023-07010-7   Lu2024         FQAH effect in multilayer graphene
  10.1038/s41586-024-08134-0   Anderson2024   Trion sensing of a zero-field CFL
  10.1038/s41586-026-10101-w   Li2026         Fractional charges via anyon–trions
  10.1038/s41586-025-10048-4   Cai2026        Optical switching of a moiré Chern ferromagnet
  10.1038/s41586-025-09777-3   Holtzmann2026  Optical control of integer and fractional CIs
  10.1038/s41586-025-08954-8   Wang2025       Hidden states and dynamics of fractional fillings
  10.1038/s41586-022-04520-8   Huang2022      Chiral and slow plasmons in TBG
  10.1038/s41586-019-1226-z    Wang2019       Epitaxial growth of 100-cm2 hBN
  10.1038/s41586-019-0957-1    Seyler2019     Moiré-trapped valley excitons
  10.1038/s41586-020-2085-3    Tang2020       Simulation of Hubbard model physics
  10.1038/s41586-023-06452-3   Zeng2023       Thermodynamic evidence of FCI
  10.1038/s41586-025-10049-3   Xia2026        Bandwidth-tuned Mott transition
  10.1038/s41586-024-08116-2   Xia2025        Superconductivity in twisted bilayer WSe2
  10.1038/s41586-021-04171-1   Li2021b        QAH from intertwined moiré bands
  10.1038/s41586-026-11274-0   Sun2026        Twist-angle-dependent phase diagrams
  （另有 10.1038/nature26160 / nature26154 两篇老 DOI，同一 publisher 路径）

Science (3)
  10.1126/science.ado6038      Qin2024        Interfacial epitaxy of rhombohedral TMD
  10.1126/science.ade1220      Yuan2023       Geometric deep optical sensing
  10.1126/science.adj8272      Sha2024        Chern insulator in ABCA-tetralayer graphene

ACS (5)
  10.1021/acsami.5c15996       Zhang2025      TaCoTe2 photodetector
  10.1021/acsnano.6c08364      Rachmavisista2026  Optical memristors
  10.1021/acsnano.1c06286      Dai2022b       LWIR photodetection
  10.1021/acsnano.0c04329      Dai2020        Self-powered photodetector
  10.1021/acs.nanolett.9b03642 Dai2020b       Piezoelectric effect in MoS2

IOP (4)
  10.1088/0256-307x/40/4/047303    Wu2023b    Twisted quadrilayer MoS2 (CPL)
  10.1088/0256-307x/40/11/117201   Wang2023b  Moiré synaptic transistor (CPL)
  10.1088/1742-5468/ab99bf        Zheng2020  Fermi–Hubbard on nonbipartite lattices
  10.1088/2053-1583/acef3a        Zhang2023  MnBi2Te4 photocurrent (2D Mater.)

AIP (2)
  10.1063/5.0269647            Liu2025       Nb3SiTe6 polarized Raman
  10.1063/5.0240482            Liu2025b      NbOI2 coercive field

PRL/PRX (2)、NSR (2)、Nat. 子刊 (3)、arXiv (1)、其他 (3)
  10.1103/gt9l-954n  Chang2026b  | 10.1103/pd11-t29w  Liu2026
  10.1093/nsr/nwaf464 Yang2025  | 10.1093/nsr/nwaf402 Fan2025
  10.1038/s41567-023-02077-5 Park2023b | 10.1038/s41563-020-0715-7 Liu2020
  10.1038/s41565-020-00783-2 Tang2021
  10.48550/arxiv.2605.18407 Shi2026 (arXiv: 只有 ancillary files 才有值)
  10.1038/s42254-021-00388-1 Bao2021 (综述，可能无 SI)
```

## 6. 相关文件位置

- 服务日志：`/home/cxxiao/.local/state/academic-mcp/server.log`（搜 `supplement`）
- 每篇索引：`/home/cxxiao/data/academic/supp/<doi_key>/index.json`（含 `status / sources / notes / files[]`）
- 代码：`/home/cxxiao/academic-mcp/academic_mcp/supplement.py`
  - `discover()`（第 744 行起，第 3/4 步判定）
  - `_needs_retry()`（1167）、`ensure()`（1235）
  - `links_from_html()`（407）、`_looks_like_challenge()`（468）
- 工具注册：`/home/cxxiao/.dsh/.agent-presets/academic/plugins/academic-tools.mjs`（`get_paper` 调用点 3471）

---
*本报告由文献库会话生成：106 篇真实论文的批量抓取统计，可作为验收基线。*
