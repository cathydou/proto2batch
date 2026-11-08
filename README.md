# SupplyChain-Agent

面向早期硬件团队的供应链智能决策体。

## 快速开始

\`\`\`bash
# 1. 激活虚拟环境
source venv/bin/activate

# 2. 安装依赖
pip install -r requirements.txt

# 3. 运行
python -m supplychain run cases/esp32_desktop_robot
\`\`\`

## 项目结构

- `cases/` - 样例输入（BOM、需求文档、固件配置）
- `src/supplychain/` - 核心代码
- `data/` - 策略文件、词表、供应商数据
- `out/` - 输出目录（trace.json、report.html、询价包）
