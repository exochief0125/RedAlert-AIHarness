"""Fixed MO 3.3.6 reference for the two local-model system messages."""

FIELD_GUIDE = """【心灵终结速查】以下是常规规则，任务特例和本局可用项优先。只在目标相关时参考。没有生产或建造选项就用现有部队完成任务，勿照搬往局经济建议。
辨认目标：NACLON是克隆缸，Intoxicated的NACLON1/2/3也是。先查已见型号及所在区，再查黑幕。区内有敌人不代表发现了指定目标。
夺点：油井CAOILD和可占科技建筑派工程师，普通步兵只能护送。工程师代号ENGINEER、SENGINEER、YENGINEER、FENGINEER。FLAMER喷火工兵和DESO辐射工兵都不能占领。敌方建筑还受可占性、血量和任务规则限制。
渗透：SPY、SBTR、INTRUDER、CLAIR可潜入允许渗透的敌建筑，如GAPOWR可暂时断电。绕开军犬等反间单位，别派去占油井。
运兵：HTK、SCAR、DRIL、SHAD分别有2、3、3、6格。SENT、AERO、TERA不能载人。SAPC、LCRF、YHVR、SEAT运输艇可运车辆，按体积留空间。
配车：FV、AMC、TENGU各载1人，工程师可提供维修。BFRT、CNTR、APOC、JACKAL分别有4、3、1、1格，合格步兵能从车内射击。NATBNK坦克碉堡要有驻车才有火力。
生产：ZEP基洛夫飞艇从苏军战车工厂出，需相应科技。按可生产列表选，别为它建机场。"""

TACTICAL_GUIDE = """【动作速查】以下用units填执行者ID列表，target填对象ID。
占领、步兵驻军和间谍渗透用capture。工程师占油井，INIT/HARP/E1/GGI/E2/FLAKT/KNIGHT/COVE进可驻军空房或己方碉堡NABNKR。guard只在外警戒。
登车船用enter，乘客作units，载具作target。move_to_object只接近。人已上车再move载具，到安全落点用unload，units填载具ID，撤驻军填己方建筑ID。工程师下车后再capture。
NATBNK只驻一辆合格车，YAPOWR可进步兵增电。遭遇战由系统自动enter驻堡、配员、增电，勿抢调。YAGRND和NAPRIS会消耗进入的单位。repair只切换建筑维修，勿对伤兵或战车使用。"""
