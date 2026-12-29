"""
万得风格全品种预置目录与动态代码解析器 (core/catalog.py)

覆盖范围：
1. 国内五大期货交易所大宗商品主力连续与任意交割月合约（黑色、有色贵金属、能化、农产品）。
2. 大宗商品期现基差与交易所注册仓单库存。
3. A股股票（全市场 5500+ 只沪深京个股，支持后复权 hfq / 前复权 qfq / 不复权 none 三种学术与看盘口径）及代表性商品联动龙头股。
4. A股核心宽基指数与申万一级行业指数（有色金属、钢铁、煤炭、石油石化、农林牧渔、基础化工、电力设备、非银金融）。
5. 中金所金融期货（股指期货 IF/IC/IM/IH、国债期货 T/TL/TF/TS）。
6. 宏观经济指标库 EDB（PPI、CPI、PMI、M2、中债10年期国债无风险收益率）与外盘大宗商品（COMEX/NYMEX/CBOT）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class CatalogItem:
    dataset_id: str          # 本地数据库唯一标识
    name: str                # 标准中文名称
    category: str            # 一级分类
    sub_category: str        # 二级分类
    exchange: str            # 交易所或发布机构
    fetcher_type: str        # 拉取适配器类型
    symbol: str              # 底层接口代码
    freq: str                # D=日度, W=周度, M=月度
    unit: str                # 计量单位
    table_type: str          # ohlcv 或 series
    default_field: str       # close / settle / value
    notes: str               # 口径说明


ADJ_LABELS: Dict[str, str] = {
    "hfq": "后复权",
    "qfq": "前复权",
    "none": "不复权",
}


def infer_a_share_exchange(code6: str) -> tuple[str, str]:
    """根据 6 位 A 股代码推断市场前缀 (sh/sz/bj) 与交易所名称"""
    if code6.startswith(("6", "900")):
        return "sh", "SSE (上海证券交易所)"
    if code6.startswith(("0", "2", "3")):
        return "sz", "SZSE (深圳证券交易所)"
    if code6.startswith(("4", "8", "92")):
        return "bj", "BSE (北京证券交易所)"
    return "sh", "SSE/SZSE (A股市场)"


# ==============================================================================
# 预置核心品种目录（支持无表情符号严谨分类）
# ==============================================================================
PRESET_CATALOG: List[CatalogItem] = [
    # --------------------------------------------------------------------------
    # 1. 商品期货 - 黑色建材
    # --------------------------------------------------------------------------
    CatalogItem("FUT_MAIN_RB0", "螺纹钢主力连续 (RB0.SHF)", "01 期货-黑色建材", "主力连续", "SHFE", "futures_main", "RB0", "D", "元/吨", "ohlcv", "close", "上期所螺纹钢主力连续日线，同时含收盘价(close)、结算价(settle)与持仓量(open_interest)。"),
    CatalogItem("FUT_MAIN_HC0", "热轧卷板主力连续 (HC0.SHF)", "01 期货-黑色建材", "主力连续", "SHFE", "futures_main", "HC0", "D", "元/吨", "ohlcv", "close", "上期所热轧卷板主力连续日线，常与螺纹钢构造卷螺差。"),
    CatalogItem("FUT_MAIN_I0", "铁矿石主力连续 (I0.DCE)", "01 期货-黑色建材", "主力连续", "DCE", "futures_main", "I0", "D", "元/吨", "ohlcv", "close", "大商所铁矿石主力连续日线，常与螺纹钢构造螺矿比。"),
    CatalogItem("FUT_MAIN_J0", "焦炭主力连续 (J0.DCE)", "01 期货-黑色建材", "主力连续", "DCE", "futures_main", "J0", "D", "元/吨", "ohlcv", "close", "大商所焦炭主力连续日线。"),
    CatalogItem("FUT_MAIN_JM0", "焦煤主力连续 (JM0.DCE)", "01 期货-黑色建材", "主力连续", "DCE", "futures_main", "JM0", "D", "元/吨", "ohlcv", "close", "大商所焦煤主力连续日线。"),
    CatalogItem("FUT_MAIN_FG0", "玻璃主力连续 (FG0.CZC)", "01 期货-黑色建材", "主力连续", "CZCE", "futures_main", "FG0", "D", "元/吨", "ohlcv", "close", "郑商所玻璃主力连续日线。"),

    # --------------------------------------------------------------------------
    # 2. 商品期货 - 有色、贵金属与新能源金属
    # --------------------------------------------------------------------------
    CatalogItem("FUT_MAIN_CU0", "沪铜主力连续 (CU0.SHF)", "02 期货-有色贵金属", "主力连续", "SHFE", "futures_main", "CU0", "D", "元/吨", "ohlcv", "close", "上期所阴极铜主力连续日线。"),
    CatalogItem("FUT_MAIN_AL0", "沪铝主力连续 (AL0.SHF)", "02 期货-有色贵金属", "主力连续", "SHFE", "futures_main", "AL0", "D", "元/吨", "ohlcv", "close", "上期所沪铝主力连续日线。"),
    CatalogItem("FUT_MAIN_ZN0", "沪锌主力连续 (ZN0.SHF)", "02 期货-有色贵金属", "主力连续", "SHFE", "futures_main", "ZN0", "D", "元/吨", "ohlcv", "close", "上期所沪锌主力连续日线。"),
    CatalogItem("FUT_MAIN_NI0", "沪镍主力连续 (NI0.SHF)", "02 期货-有色贵金属", "主力连续", "SHFE", "futures_main", "NI0", "D", "元/吨", "ohlcv", "close", "上期所沪镍主力连续日线。"),
    CatalogItem("FUT_MAIN_AU0", "沪金主力连续 (AU0.SHF)", "02 期货-有色贵金属", "主力连续", "SHFE", "futures_main", "AU0", "D", "元/克", "ohlcv", "close", "上期所黄金主力连续日线（注意计价单位为元/克）。"),
    CatalogItem("FUT_MAIN_AG0", "沪银主力连续 (AG0.SHF)", "02 期货-有色贵金属", "主力连续", "SHFE", "futures_main", "AG0", "D", "元/千克", "ohlcv", "close", "上期所白银主力连续日线（计价单位为元/千克，算金银比时沪金需乘1000）。"),
    CatalogItem("FUT_MAIN_LC0", "碳酸锂主力连续 (LC0.GFE)", "02 期货-有色贵金属", "主力连续", "GFEX", "futures_main", "LC0", "D", "元/吨", "ohlcv", "close", "广期所碳酸锂主力连续日线（2023年7月上市）。"),
    CatalogItem("FUT_MAIN_SI0", "工业硅主力连续 (SI0.GFE)", "02 期货-有色贵金属", "主力连续", "GFEX", "futures_main", "SI0", "D", "元/吨", "ohlcv", "close", "广期所工业硅主力连续日线。"),

    # --------------------------------------------------------------------------
    # 3. 商品期货 - 能源化工
    # --------------------------------------------------------------------------
    CatalogItem("FUT_MAIN_SC0", "原油主力连续 (SC0.INE)", "03 期货-能源化工", "主力连续", "INE", "futures_main", "SC0", "D", "元/桶", "ohlcv", "close", "上期能源人民币原油主力连续日线。"),
    CatalogItem("FUT_MAIN_FU0", "燃料油主力连续 (FU0.SHF)", "03 期货-能源化工", "主力连续", "SHFE", "futures_main", "FU0", "D", "元/吨", "ohlcv", "close", "上期所高硫燃料油主力连续日线。"),
    CatalogItem("FUT_MAIN_TA0", "PTA主力连续 (TA0.CZC)", "03 期货-能源化工", "主力连续", "CZCE", "futures_main", "TA0", "D", "元/吨", "ohlcv", "close", "郑商所PTA主力连续日线。"),
    CatalogItem("FUT_MAIN_MA0", "甲醇主力连续 (MA0.CZC)", "03 期货-能源化工", "主力连续", "CZCE", "futures_main", "MA0", "D", "元/吨", "ohlcv", "close", "郑商所甲醇主力连续日线。"),
    CatalogItem("FUT_MAIN_SA0", "纯碱主力连续 (SA0.CZC)", "03 期货-能源化工", "主力连续", "CZCE", "futures_main", "SA0", "D", "元/吨", "ohlcv", "close", "郑商所纯碱主力连续日线。"),
    CatalogItem("FUT_MAIN_L0", "聚乙烯主力连续 (L0.DCE)", "03 期货-能源化工", "主力连续", "DCE", "futures_main", "L0", "D", "元/吨", "ohlcv", "close", "大商所LLDPE主力连续日线。"),
    CatalogItem("FUT_MAIN_PP0", "聚丙烯主力连续 (PP0.DCE)", "03 期货-能源化工", "主力连续", "DCE", "futures_main", "PP0", "D", "元/吨", "ohlcv", "close", "大商所聚丙烯主力连续日线。"),
    CatalogItem("FUT_MAIN_RU0", "天然橡胶主力连续 (RU0.SHF)", "03 期货-能源化工", "主力连续", "SHFE", "futures_main", "RU0", "D", "元/吨", "ohlcv", "close", "上期所天然橡胶主力连续日线。"),

    # --------------------------------------------------------------------------
    # 4. 商品期货 - 农产品
    # --------------------------------------------------------------------------
    CatalogItem("FUT_MAIN_M0", "豆粕主力连续 (M0.DCE)", "04 期货-农产品", "主力连续", "DCE", "futures_main", "M0", "D", "元/吨", "ohlcv", "close", "大商所豆粕主力连续日线。"),
    CatalogItem("FUT_MAIN_Y0", "豆油主力连续 (Y0.DCE)", "04 期货-农产品", "主力连续", "DCE", "futures_main", "Y0", "D", "元/吨", "ohlcv", "close", "大商所豆油主力连续日线。"),
    CatalogItem("FUT_MAIN_P0", "棕榈油主力连续 (P0.DCE)", "04 期货-农产品", "主力连续", "DCE", "futures_main", "P0", "D", "元/吨", "ohlcv", "close", "大商所棕榈油主力连续日线。"),
    CatalogItem("FUT_MAIN_C0", "玉米主力连续 (C0.DCE)", "04 期货-农产品", "主力连续", "DCE", "futures_main", "C0", "D", "元/吨", "ohlcv", "close", "大商所玉米主力连续日线。"),
    CatalogItem("FUT_MAIN_LH0", "生猪主力连续 (LH0.DCE)", "04 期货-农产品", "主力连续", "DCE", "futures_main", "LH0", "D", "元/吨", "ohlcv", "close", "大商所生猪主力连续日线。"),
    CatalogItem("FUT_MAIN_CF0", "棉花主力连续 (CF0.CZC)", "04 期货-农产品", "主力连续", "CZCE", "futures_main", "CF0", "D", "元/吨", "ohlcv", "close", "郑商所棉花主力连续日线。"),
    CatalogItem("FUT_MAIN_SR0", "白糖主力连续 (SR0.CZC)", "04 期货-农产品", "主力连续", "CZCE", "futures_main", "SR0", "D", "元/吨", "ohlcv", "close", "郑商所白糖主力连续日线。"),

    # --------------------------------------------------------------------------
    # 5. 期现基差与仓单库存
    # --------------------------------------------------------------------------
    CatalogItem("SPOT_BASIS_RB", "螺纹钢期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "RB", "D", "元/吨", "series", "value", "含现货价(spot_price)、期货价(futures_price)、基差(value=现货-期货)与基差率%(basis_rate)。"),
    CatalogItem("SPOT_BASIS_I", "铁矿石期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "I", "D", "元/吨", "series", "value", "铁矿石现货价格、期货价格与基差序列。"),
    CatalogItem("SPOT_BASIS_CU", "阴极铜期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "CU", "D", "元/吨", "series", "value", "铜现货价格、期货价格与基差序列。"),
    CatalogItem("SPOT_BASIS_AU", "黄金期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "AU", "D", "元/克", "series", "value", "黄金现货价、沪金主力价与基差序列。"),
    CatalogItem("SPOT_BASIS_M", "豆粕期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "M", "D", "元/吨", "series", "value", "豆粕现货价、期货价与基差序列。"),
    CatalogItem("SPOT_BASIS_TA", "PTA期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "TA", "D", "元/吨", "series", "value", "PTA现货价、期货价与基差序列。"),
    CatalogItem("SPOT_BASIS_SA", "纯碱期现价格与基差", "05 期现基差与库存", "期现基差", "99期货/生意社", "spot_basis", "SA", "D", "元/吨", "series", "value", "纯碱现货价、期货价与基差序列。"),
    CatalogItem("INV_FUT_RB", "螺纹钢交易所注册仓单库存", "05 期现基差与库存", "交易所库存", "SHFE/99期货", "futures_inventory", "螺纹钢", "D", "吨", "series", "value", "上期所螺纹钢库存仓单历史序列。"),
    CatalogItem("INV_FUT_CU", "沪铜交易所注册仓单库存", "05 期现基差与库存", "交易所库存", "SHFE/99期货", "futures_inventory", "沪铜", "D", "吨", "series", "value", "上期所阴极铜库存仓单历史序列。"),
    CatalogItem("INV_FUT_M", "豆粕交易所注册仓单库存", "05 期现基差与库存", "交易所库存", "DCE/99期货", "futures_inventory", "豆粕", "D", "手", "series", "value", "大商所豆粕注册仓单历史序列。"),
    CatalogItem("INV_FUT_SA", "纯碱交易所注册仓单库存", "05 期现基差与库存", "交易所库存", "CZCE/99期货", "futures_inventory", "纯碱", "D", "手", "series", "value", "郑商所纯碱注册仓单历史序列。"),

    # --------------------------------------------------------------------------
    # 6. A股股票 - 大宗商品产业链代表龙头（预置快捷模板，另支持全市场5500+只个股输入代码即拉）
    # --------------------------------------------------------------------------
    CatalogItem("STK_HFQ_601899", "紫金矿业 [后复权] (601899.SH)", "06 A股个股-商品与权重", "有色黄金龙头", "SSE", "a_stock", "601899:hfq", "D", "元", "ohlcv", "close", "黄金与铜矿龙头A股后复权日线（学术论文计算股票长期真实收益率标准口径，常与沪金AU0/沪铜CU0做期股联动实证）。"),
    CatalogItem("STK_QFQ_601899", "紫金矿业 [前复权] (601899.SH)", "06 A股个股-商品与权重", "有色黄金龙头", "SSE", "a_stock", "601899:qfq", "D", "元", "ohlcv", "close", "紫金矿业前复权日线（最新股价对齐当前盘面，适合K线技术走势分析）。"),
    CatalogItem("STK_HFQ_600362", "江西铜业 [后复权] (600362.SH)", "06 A股个股-商品与权重", "铜冶炼龙头", "SSE", "a_stock", "600362:hfq", "D", "元", "ohlcv", "close", "国内铜冶炼龙头后复权日线，常与沪铜(CU0)研究套期保值与风险敞口。"),
    CatalogItem("STK_HFQ_002460", "赣锋锂业 [后复权] (002460.SZ)", "06 A股个股-商品与权重", "新能源锂矿龙头", "SZSE", "a_stock", "002460:hfq", "D", "元", "ohlcv", "close", "锂盐龙头后复权日线，常与广期所碳酸锂期货(LC0)研究期股价格发现关系。"),
    CatalogItem("STK_HFQ_600019", "宝钢股份 [后复权] (600019.SH)", "06 A股个股-商品与权重", "钢铁制造龙头", "SSE", "a_stock", "600019:hfq", "D", "元", "ohlcv", "close", "钢铁龙头后复权日线，常与螺纹钢(RB0)、热卷(HC0)、铁矿石(I0)做钢厂利润与股价传导研究。"),
    CatalogItem("STK_HFQ_601088", "中国神华 [后复权] (601088.SH)", "06 A股个股-商品与权重", "煤炭能源龙头", "SSE", "a_stock", "601088:hfq", "D", "元", "ohlcv", "close", "煤炭能源高股息龙头后复权日线。"),
    CatalogItem("STK_HFQ_601857", "中国石油 [后复权] (601857.SH)", "06 A股个股-商品与权重", "油气石化龙头", "SSE", "a_stock", "601857:hfq", "D", "元", "ohlcv", "close", "国内油气龙头后复权日线，常与上海原油期货(SC0)及WTI原油对比。"),
    CatalogItem("STK_HFQ_002714", "牧原股份 [后复权] (002714.SZ)", "06 A股个股-商品与权重", "生猪养殖龙头", "SZSE", "a_stock", "002714:hfq", "D", "元", "ohlcv", "close", "生猪养殖龙头后复权日线，常与大商所生猪期货(LH0)、豆粕(M0)、玉米(C0)研究养殖套保效率。"),
    CatalogItem("STK_HFQ_600519", "贵州茅台 [后复权] (600519.SH)", "06 A股个股-商品与权重", "沪深300核心权重", "SSE", "a_stock", "600519:hfq", "D", "元", "ohlcv", "close", "A股核心消费权重股后复权日线。"),

    # --------------------------------------------------------------------------
    # 7. 股票指数 - 宽基指数与申万一级商品周期行业指数
    # --------------------------------------------------------------------------
    CatalogItem("IDX_SH000001", "上证综合指数 (000001.SH)", "07 股票指数与申万行业", "核心宽基指数", "SSE", "cn_index", "sh000001", "D", "点", "ohlcv", "close", "上海证券交易所综合股价指数日线。"),
    CatalogItem("IDX_SZ399001", "深证成份指数 (399001.SZ)", "07 股票指数与申万行业", "核心宽基指数", "SZSE", "cn_index", "sz399001", "D", "点", "ohlcv", "close", "深圳证券交易所成份股价指数日线。"),
    CatalogItem("IDX_SZ399006", "创业板指数 (399006.SZ)", "07 股票指数与申万行业", "核心宽基指数", "SZSE", "cn_index", "sz399006", "D", "点", "ohlcv", "close", "深交所创业板指数日线。"),
    CatalogItem("IDX_SH000016", "上证50指数 (000016.SH)", "07 股票指数与申万行业", "股指期货标的指数", "SSE/CSI", "cn_index", "sh000016", "D", "点", "ohlcv", "close", "中金所上证50股指期货(IH)标的现货指数。"),
    CatalogItem("IDX_SH000300", "沪深300指数 (000300.SH)", "07 股票指数与申万行业", "股指期货标的指数", "CSI", "cn_index", "sh000300", "D", "点", "ohlcv", "close", "中金所沪深300股指期货(IF)标的现货指数，股市系统性风险因子(MKT)核心基准。"),
    CatalogItem("IDX_SH000905", "中证500指数 (000905.SH)", "07 股票指数与申万行业", "股指期货标的指数", "CSI", "cn_index", "sh000905", "D", "点", "ohlcv", "close", "中金所中证500股指期货(IC)标的现货指数。"),
    CatalogItem("IDX_SH000852", "中证1000指数 (000852.SH)", "07 股票指数与申万行业", "股指期货标的指数", "CSI", "cn_index", "sh000852", "D", "点", "ohlcv", "close", "中金所中证1000股指期货(IM)标的现货指数。"),
    CatalogItem("SW_IDX_801050", "申万一级: 有色金属指数 (801050.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801050", "D", "点", "ohlcv", "close", "申万有色金属一级行业指数（1999年基期1000点），研究有色期货与A股有色板块溢出效应的权威基准。"),
    CatalogItem("SW_IDX_801040", "申万一级: 钢铁指数 (801040.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801040", "D", "点", "ohlcv", "close", "申万钢铁一级行业指数，对应黑色系期货产业链。"),
    CatalogItem("SW_IDX_801950", "申万一级: 煤炭指数 (801950.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801950", "D", "点", "ohlcv", "close", "申万煤炭一级行业指数，对应双焦与动力煤产业链。"),
    CatalogItem("SW_IDX_801960", "申万一级: 石油石化指数 (801960.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801960", "D", "点", "ohlcv", "close", "申万石油石化一级行业指数，对应原油与化工链。"),
    CatalogItem("SW_IDX_801030", "申万一级: 基础化工指数 (801030.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801030", "D", "点", "ohlcv", "close", "申万基础化工一级行业指数，对应纯碱/甲醇/聚烯烃等化工期货。"),
    CatalogItem("SW_IDX_801010", "申万一级: 农林牧渔指数 (801010.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801010", "D", "点", "ohlcv", "close", "申万农林牧渔一级行业指数，对应豆粕/玉米/生猪等农产品期货。"),
    CatalogItem("SW_IDX_801730", "申万一级: 电力设备指数 (801730.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801730", "D", "点", "ohlcv", "close", "申万电力设备（含锂电光伏）一级行业指数，对应碳酸锂/工业硅期货。"),
    CatalogItem("SW_IDX_801790", "申万一级: 非银金融指数 (801790.SI)", "07 股票指数与申万行业", "申万行业指数", "申万宏源研究", "sw_index", "801790", "D", "点", "ohlcv", "close", "申万非银金融（券商保险期货概念）一级行业指数。"),

    # --------------------------------------------------------------------------
    # 8. 中金所金融期货
    # --------------------------------------------------------------------------
    CatalogItem("FUT_MAIN_IF0", "沪深300股指期货主力连续 (IF0.CFE)", "08 金融期货(中金所)", "股指期货", "CFFEX", "futures_main", "IF0", "D", "点", "ohlcv", "close", "中金所沪深300股指期货主力连续日线。"),
    CatalogItem("FUT_MAIN_IH0", "上证50股指期货主力连续 (IH0.CFE)", "08 金融期货(中金所)", "股指期货", "CFFEX", "futures_main", "IH0", "D", "点", "ohlcv", "close", "中金所上证50股指期货主力连续日线。"),
    CatalogItem("FUT_MAIN_IC0", "中证500股指期货主力连续 (IC0.CFE)", "08 金融期货(中金所)", "股指期货", "CFFEX", "futures_main", "IC0", "D", "点", "ohlcv", "close", "中金所中证500股指期货主力连续日线。"),
    CatalogItem("FUT_MAIN_IM0", "中证1000股指期货主力连续 (IM0.CFE)", "08 金融期货(中金所)", "股指期货", "CFFEX", "futures_main", "IM0", "D", "点", "ohlcv", "close", "中金所中证1000股指期货主力连续日线。"),
    CatalogItem("FUT_MAIN_T0", "10年期国债期货主力连续 (T0.CFE)", "08 金融期货(中金所)", "国债期货", "CFFEX", "futures_main", "T0", "D", "元", "ohlcv", "close", "中金所10年期国债期货主力连续日线。"),
    CatalogItem("FUT_MAIN_TL0", "30年期国债期货主力连续 (TL0.CFE)", "08 金融期货(中金所)", "国债期货", "CFFEX", "futures_main", "TL0", "D", "元", "ohlcv", "close", "中金所30年期国债期货主力连续日线。"),

    # --------------------------------------------------------------------------
    # 9. 外盘大宗商品与宏观经济指标库 (EDB)
    # --------------------------------------------------------------------------
    CatalogItem("EXT_COMEX_GC", "COMEX黄金期货连续 (GC.CMX)", "09 外盘商品与宏观EDB", "外盘大宗商品", "COMEX", "foreign_futures", "GC=F", "D", "美元/盎司", "ohlcv", "close", "纽约商品交易所COMEX黄金连续日线。"),
    CatalogItem("EXT_COMEX_SI", "COMEX白银期货连续 (SI.CMX)", "09 外盘商品与宏观EDB", "外盘大宗商品", "COMEX", "foreign_futures", "SI=F", "D", "美元/盎司", "ohlcv", "close", "纽约商品交易所COMEX白银连续日线。"),
    CatalogItem("EXT_COMEX_HG", "COMEX铜期货连续 (HG.CMX)", "09 外盘商品与宏观EDB", "外盘大宗商品", "COMEX", "foreign_futures", "HG=F", "D", "美分/磅", "ohlcv", "close", "纽约商品交易所COMEX铜连续日线。"),
    CatalogItem("EXT_NYMEX_CL", "WTI原油期货连续 (CL.NYM)", "09 外盘商品与宏观EDB", "外盘大宗商品", "NYMEX", "foreign_futures", "CL=F", "D", "美元/桶", "ohlcv", "close", "NYMEX轻质低硫原油期货连续日线。"),
    CatalogItem("EXT_ICE_BZ", "Brent布伦特原油连续 (BZ.ICE)", "09 外盘商品与宏观EDB", "外盘大宗商品", "ICE", "foreign_futures", "BZ=F", "D", "美元/桶", "ohlcv", "close", "洲际交易所布伦特原油连续日线。"),
    CatalogItem("EXT_CBOT_ZS", "CBOT大豆期货连续 (ZS.CBT)", "09 外盘商品与宏观EDB", "外盘大宗商品", "CBOT", "foreign_futures", "ZS=F", "D", "美分/蒲式耳", "ohlcv", "close", "芝加哥期货交易所美豆连续日线。"),
    CatalogItem("MACRO_CN_PPI", "中国PPI工业生产者出厂价格当月同比(%)", "09 外盘商品与宏观EDB", "宏观EDB-通胀", "国家统计局", "macro_cn", "PPI_YOY", "M", "%", "series", "value", "国家统计局月度PPI同比增速（日期已规范化至月末）。"),
    CatalogItem("MACRO_CN_CPI", "中国CPI居民消费价格当月同比(%)", "09 外盘商品与宏观EDB", "宏观EDB-通胀", "国家统计局", "macro_cn", "CPI_YOY", "M", "%", "series", "value", "国家统计局月度CPI同比增速（日期已规范化至月末）。"),
    CatalogItem("MACRO_CN_PMI", "中国官方制造业PMI指数", "09 外盘商品与宏观EDB", "宏观EDB-景气", "国家统计局", "macro_cn", "PMI_MFG", "M", "%", "series", "value", "国家统计局月度制造业PMI（50为荣枯线）。"),
    CatalogItem("MACRO_CN_M2", "中国M2货币供应量同比(%)", "09 外盘商品与宏观EDB", "宏观EDB-货币", "中国人民银行", "macro_cn", "M2_YOY", "M", "%", "series", "value", "央行月度广义货币M2同比增速。"),
    CatalogItem("MACRO_CN_CN10Y", "中债10年期国债到期收益率(%)", "09 外盘商品与宏观EDB", "宏观EDB-利率", "中债登/东财", "macro_cn", "CN10Y", "D", "%", "series", "value", "日度中国10年期国债无风险基准收益率。"),
]

CATALOG_BY_ID: Dict[str, CatalogItem] = {item.dataset_id: item for item in PRESET_CATALOG}


def search_catalog(keyword: str = "", category: Optional[str] = None) -> List[CatalogItem]:
    kw = keyword.strip().lower()
    results = []
    for item in PRESET_CATALOG:
        if category and category not in ("全部", "ALL") and item.category != category:
            continue
        if kw:
            haystack = f"{item.dataset_id} {item.name} {item.symbol} {item.exchange} {item.notes} {item.category}".lower()
            if kw not in haystack:
                continue
        results.append(item)
    return results


def build_a_stock_item(code6: str, stock_name: Optional[str] = None, adjust: str = "hfq") -> CatalogItem:
    """动态构造任意沪深京 6 位 A 股个股 CatalogItem（默认 hfq 后复权，支持 qfq 前复权、none 不复权）"""
    clean_code = re.sub(r"\D", "", code6)[:6]
    adj = adjust.lower() if adjust.lower() in ("hfq", "qfq", "none") else "hfq"
    dataset_id = f"STK_{adj.upper()}_{clean_code}"
    if dataset_id in CATALOG_BY_ID:
        return CATALOG_BY_ID[dataset_id]

    mkt_prefix, exch_name = infer_a_share_exchange(clean_code)
    suffix = mkt_prefix.upper()
    adj_cn = ADJ_LABELS[adj]
    base_name = stock_name.strip() if stock_name else f"A股 {clean_code}"
    display_name = f"{base_name} [{adj_cn}] ({clean_code}.{suffix})"
    note_map = {
        "hfq": "A股个股后复权日线（计入历次分红送转再投资，金融学实证论文计算股票收益率标准口径），同时附带换手率与成交额。",
        "qfq": "A股个股前复权日线（最新价与当前盘面一致，适合K线技术分析）。",
        "none": "A股个股不复权原始成交价格日线（适合计算历史当日真实市值或期现名义价格比对）。",
    }
    return CatalogItem(
        dataset_id=dataset_id,
        name=display_name,
        category="06 A股个股-商品与权重",
        sub_category=f"A股日线({adj_cn})",
        exchange=exch_name,
        fetcher_type="a_stock",
        symbol=f"{clean_code}:{adj}",
        freq="D",
        unit="元",
        table_type="ohlcv",
        default_field="close",
        notes=note_map[adj],
    )


def build_sw_index_item(sw_code: str, custom_name: Optional[str] = None) -> CatalogItem:
    """动态构造任意申万行业指数 (801xxx) CatalogItem"""
    clean_code = re.sub(r"\D", "", sw_code)[:6]
    dataset_id = f"SW_IDX_{clean_code}"
    if dataset_id in CATALOG_BY_ID:
        return CATALOG_BY_ID[dataset_id]
    return CatalogItem(
        dataset_id=dataset_id,
        name=custom_name or f"申万行业指数 ({clean_code}.SI)",
        category="07 股票指数与申万行业",
        sub_category="申万行业指数",
        exchange="申万宏源研究",
        fetcher_type="sw_index",
        symbol=clean_code,
        freq="D",
        unit="点",
        table_type="ohlcv",
        default_field="close",
        notes=f"申万宏源研究发布的行业指数 {clean_code} 历史日线。",
    )


def build_custom_futures_item(symbol: str, custom_name: Optional[str] = None) -> CatalogItem:
    """动态构造任意国内期货主力连续(如 AP0, AO0)或具体交割月合约(如 RB2510, CU2506, IF2509)"""
    clean_sym = symbol.strip().upper().split(".")[0]
    # 仅字母+单个0（如 RB0、I0、AU0）为主力连续；具体交割月如 RB2510（10月合约）不应误判为主力连续
    is_main = bool(re.match(r"^[A-Z]{1,2}0$", clean_sym))
    prefix = "FUT_MAIN" if is_main else "FUT_CONT"
    dataset_id = f"{prefix}_{clean_sym}"
    if dataset_id in CATALOG_BY_ID:
        return CATALOG_BY_ID[dataset_id]

    sub_cat = "主力连续" if is_main else "具体交割合约"
    display_name = custom_name or f"期货合约 {clean_sym} ({sub_cat})"
    note = (
        "国内期货主力连续合约日线（含开高低收、结算价、成交量、持仓量）。"
        if is_main
        else f"国内期货具体交割月份合约 {clean_sym} 日线（无主力换月跳空，适合精确计算单合约收益率波动与跨期价差）。"
    )
    return CatalogItem(
        dataset_id=dataset_id,
        name=display_name,
        category="01 期货-自定义合约",
        sub_category=sub_cat,
        exchange="国内期货交易所",
        fetcher_type="futures_main" if is_main else "futures_contract",
        symbol=clean_sym,
        freq="D",
        unit="标准报价单位",
        table_type="ohlcv",
        default_field="close",
        notes=note,
    )
