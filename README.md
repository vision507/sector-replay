# 板块复盘 (sector-replay)

本地 A 股板块复盘工具：下载 **申万一级 / 二级 / 三级行业指数**（31 / 131 / 336 个）日 K，
生成「行 = 排名、列 = 交易日、格子 = 板块名 + 当日涨跌幅」热力图，并可点选板块看 K 线。

**本文件夹是完整独立程序**，不依赖 Cursor、不依赖云端 Agent。
把整个 `sector-replay` 目录拷到任意电脑，或解压同目录下的 `sector-replay.zip` 即可运行。

![UI](media/ui-preview.png)

## 一键启动（不需要打开 Cursor）

### Windows

1. 安装 [Python 3.10+](https://www.python.org/downloads/windows/)，安装时勾选 **Add python.exe to PATH**
2. 双击 `start.bat`（会自动装依赖并打开浏览器）
3. 浏览器打开 http://localhost:8501 ；关掉黑色命令行窗口即退出

### macOS / Linux

```bash
cd sector-replay          # 进入本文件夹
chmod +x start.sh
./start.sh
```

### 手动启动（任意系统）

```bash
cd sector-replay
python -m pip install -r requirements.txt
python -m streamlit run app.py
```

没有行情缓存时会自动读 `data/demo/` 里约一年的演示数据，**完全离线也能打开界面**。
要最新行情时，侧栏点「更新数据（增量）」，或：

```bash
python -m src.update                  # 申万一/二/三级（首次约数分钟，之后增量）
python -m src.update --dataset sw_l1  # 只更新一级
```

## 文件夹里有什么

```
sector-replay/
  start.bat / start.sh     # 一键启动
  app.py                   # 界面
  requirements.txt
  README.md
  .streamlit/config.toml
  src/                     # 数据下载、透视、排名、K线
  data/
    cache/                 # 本地行情缓存（parquet，可删后重下）
    demo/                  # 离线演示快照（随包提供，可直接打开）
  media/ui-preview.png
```

## 界面要点

- 申万一级 / 二级 / 三级；回看 5–250 交易日；前 N 名或「全部」
- 点击格子选中板块 + 定位日期；K 线蓝虚线对齐该日；悬停只显示涨跌幅
- K 线图设置：位置、**图表宽度 %**、高度、根数、一屏可见根数（调粗细）
- 侧栏「更新数据」= 增量下载

## 环境变量（可选）

| 变量 | 默认 | 说明 |
|---|---|---|
| `SECTOR_REPLAY_DATA_DIR` | `./data` | 数据目录 |
| `SECTOR_REPLAY_KEEP_SINCE` | `2023-01-01` | 缓存最早日期 |
| `SECTOR_REPLAY_WORKERS` | `3` | 申万下载并发 |
| `TUSHARE_TOKEN` | 空 | 可选备用数据源 |

## 说明

使用板块**指数价格**，不回溯重构成分股。概念/行业成分会随时间漂移。

上游已知缺口：申万缺 2026-10-15；部分二级/三级 `index_hist_sw` 停更，程序会用申万指数分析接口补收盘价（无开高低时按前收估算画 K 线）。
