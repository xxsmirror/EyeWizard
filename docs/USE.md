快捷命令,作用,常用带参示例
.\ew price,查忍者网价格看板与涨跌幅,.\ew price --window 6h --top 20 / .\ew price --item chaos
.\ew loop,启动后台持续定时抓取（Ctrl+C 退出）,.\ew loop
.\ew once,手动单次抓取,.\ew once --site poe_ninja（加 --dry-run 只测不落盘）
.\ew list,查看已配置的站点清单,.\ew list
.\ew sync-zh,联网同步 poe2db 国服中文通货字典,.\ew sync-zh --from-file workspace\raw\Stackable_Currency.html
.\ew fetch,抓网页/接口原始样本到 workspace/raw/,".\ew fetch ""https://..."""
.\ew test,运行全量离线 pytest 测试,.\ew test
.\ew help,查看所有快捷命令说明,.\ew help