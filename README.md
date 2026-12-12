# 全球高校教师信息系统

<div align="center"><img alt="Python 3" src="https://img.shields.io/badge/Python-3-286396"> <img alt="Output CSV" src="https://img.shields.io/badge/Output-CSV-704c92"> <img alt="License Apache-2.0" src="https://img.shields.io/badge/License-Apache--2.0-357851"></div>

[本仓库的范围](#本仓库的范围) / [本地运行](#本地运行) / [输出与核对](#输出与核对) / [许可](#许可)

本项目由上海国际知识产权学院 APJIE 期刊提出并提供资金和数据支持，使用 python 爬虫、SQL 数据库等技术，构建了一个包括全球高校教师的信息系统，支持对高校教师年龄、工作单位、科研成果等的查询。

## 本仓库的范围

这里公开的是 [APAC Faculty Profile Scraper Demo v0.3](apac_faculty_scraper_demo_v0_3/apac_faculty_scraper_demo/README.md)。它从教师主页的结构化数据或正文提取信息并导出 CSV。完整系统的 SQL 数据库和查询界面未随演示代码发布。

## 本地运行

先进入演示目录并安装依赖。

```bash
cd apac_faculty_scraper_demo_v0_3/apac_faculty_scraper_demo
python -m pip install -r requirements.txt
```

可以先用一份虚构的个人主页测试提取效果。在当前目录将下列内容保存为 UTF-8 编码的 `sample.html`。

```html
<!doctype html>
<meta charset="utf-8">
<h1>示例教师</h1>
<p>职称：副教授</p>
<p>所在单位：示例学院</p>
```

再创建 `seeds.txt`，第一行写入 `sample.html`。运行以下命令后，打开 `sample.csv` 查看结果。

```bash
python demo.py --seeds seeds.txt --out sample.csv
```

## 输出与核对

| 字段 | 核对内容 |
| --- | --- |
| `name`、`job_title`、`affiliation` | 是否与个人主页上的姓名、职称和单位一致 |
| `research_interests` | 是否正确识别研究方向 |
| `source_url`、`method`、`notes` | 输入来源、解析方法和可能的错误信息 |

在使用在线来源前，请确认有权访问和使用相应数据，并遵守站点的访问规则。提交解析问题时，请使用虚构或匿名化的 HTML 样例，并写明预期字段。

## 许可

本项目采用 [Apache License 2.0](LICENSE)。
