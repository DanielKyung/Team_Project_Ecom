"""상품 분석 테스트용 가짜 H&M DuckDB (실제 H&M 문장 표현을 본뜬 상품 6개 + 구매 기록).

기준일(데이터 마지막 날) 2020-09-22, 4주 비교 기간 2020-08-26~2020-09-22, 직전 기간 2020-07-29~2020-08-25
    0100000001 네이비 하프집업 니트(여성)  온라인 현재 30건(고객 20명) / 직전 15건 → 증가율 1.0, 매장 5건(온라인 비교에서 제외)
    0100000002 브라운 하프집업 니트(여성)  온라인 현재 10건 / 직전 0건 → 증가율 None, 표본 작음
    0200000001 브라운 브이넥 울 니트      온라인 현재 20건 / 직전 20건 → 증가율 0.0
"""

from datetime import date, timedelta

import duckdb
import pandas as pd

AS_OF = "2020-09-22"
ARTICLES = [
    # article_id, product_code, prod_name, type, group, appearance, colour, value, master, dept, index, index_group, section, garment, desc
    ("0100000001", "0100000", "Hakan half zip", "Sweater", "Garment Upper body", "Solid", "Dark Blue", "Dark", "Blue",
     "Knitwear", "Ladieswear", "Ladieswear", "Womens Everyday", "Knitwear",
     "Jumper in a soft cotton knit with a high, ribbed stand-up collar and zip at the top. Long raglan sleeves."),
    ("0100000002", "0100000", "Hakan half zip", "Sweater", "Garment Upper body", "Solid", "Yellowish Brown",
     "Medium Dusty", "Brown", "Knitwear", "Ladieswear", "Ladieswear", "Womens Everyday", "Knitwear",
     "Jumper in a soft cotton knit with a high, ribbed stand-up collar and zip at the top. Long raglan sleeves."),
    ("0200000001", "0200000", "Milan V-neck", "Sweater", "Garment Upper body", "Melange", "Yellowish Brown",
     "Medium Dusty", "Brown", "Knitwear", "Ladieswear", "Ladieswear", "Womens Everyday", "Knitwear",
     "Fine-knit jumper in soft wool with a V-neck and dropped shoulders."),
    ("0300000001", "0300000", "Cable cardigan", "Cardigan", "Garment Upper body", "Solid", "Light Purple", "Light",
     "Lilac Purple", "Knitwear", "Ladieswear", "Ladieswear", "Womens Everyday", "Knitwear",
     "Cardigan in a cable knit with buttons down the front."),
    ("0400000001", "0400000", "Basic tee", "T-shirt", "Garment Upper body", "Solid", "Black", "Dark", "Black",
     "Jersey", "Ladieswear", "Ladieswear", "Womens Basic", "Jersey Basic", "T-shirt in cotton jersey."),
    ("0500000001", "0500000", "Mens half-zip", "Sweater", "Garment Upper body", "Solid", "Dark Blue", "Dark", "Blue",
     "Knitwear", "Menswear", "Menswear", "Mens Knit", "Knitwear", "Half-zip jumper in a chunky knit."),
]
COLUMNS = ["article_id", "product_code", "prod_name", "product_type_name", "product_group_name",
           "graphical_appearance_name", "colour_group_name", "perceived_colour_value_name",
           "perceived_colour_master_name", "department_name", "index_name", "index_group_name", "section_name",
           "garment_group_name", "detail_desc"]


def articles_frame() -> pd.DataFrame:
    return pd.DataFrame(ARTICLES, columns=COLUMNS)


def _rows(article_id, n, start, channel=2, customers=None):
    customers = customers or n
    first = date.fromisoformat(start)
    return [{"t_dat": first + timedelta(days=i % 20), "customer_id": f"c{article_id[-3:]}_{i % customers}",
             "article_id": article_id, "price": 0.03, "sales_channel_id": channel} for i in range(n)]


def transactions_frame() -> pd.DataFrame:
    rows = (_rows("0100000001", 30, "2020-08-27", customers=20) + _rows("0100000001", 15, "2020-07-30")
            + _rows("0100000001", 5, "2020-08-27", channel=1)
            + _rows("0100000002", 10, "2020-08-27")
            + _rows("0200000001", 20, "2020-08-27") + _rows("0200000001", 20, "2020-07-30"))
    rows.append({"t_dat": date.fromisoformat(AS_OF), "customer_id": "c_last", "article_id": "0400000001",
                 "price": 0.01, "sales_channel_id": 2})
    return pd.DataFrame(rows)


def write_hm_db(path) -> str:
    con = duckdb.connect(str(path))
    con.execute("CREATE SCHEMA hm")
    articles, transactions = articles_frame(), transactions_frame()
    con.register("a", articles)
    con.register("t", transactions)
    con.execute("CREATE TABLE hm.articles AS SELECT * FROM a")
    con.execute("CREATE TABLE hm.transactions AS SELECT CAST(t_dat AS DATE) AS t_dat, customer_id, article_id, price, "
                "CAST(sales_channel_id AS SMALLINT) AS sales_channel_id FROM t")
    con.execute("CREATE TABLE hm.customers AS SELECT DISTINCT customer_id FROM t")
    con.close()
    return str(path)
