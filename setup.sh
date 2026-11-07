#!/bin/bash
# SupplyChain-Agent 项目初始化脚本
# 使用方法：bash setup.sh

set -e  # 遇到错误立即停止

echo "=== 1. 创建目录结构 ==="
mkdir -p cases/esp32_desktop_robot
mkdir -p src/supplychain/tools
mkdir -p out
mkdir -p docs
mkdir -p data
mkdir -p tests

echo "=== 2. 初始化 Git 仓库 ==="
git init
git add .
git commit -m "chore: 初始化项目结构"

echo "=== 3. 创建 Python 虚拟环境 ==="
python3 -m venv venv
echo "虚拟环境创建完成，请手动激活：source venv/bin/activate"

echo "=== 4. 生成 requirements.txt ==="
cat > requirements.txt << 'EOF'
pyyaml>=6.0
pandas>=2.0.0
python-docling>=2.0.0
mcp>=1.0.0
pytest>=7.0.0
EOF

echo "=== 5. 生成 .gitignore ==="
cat > .gitignore << 'EOF'
# Python
venv/
__pycache__/
*.pyc
*.pyo
.pytest_cache/

# 输出
out/
*.log

# 系统
.DS_Store
.env
EOF

echo "=== 6. 生成 README.md 框架 ==="
cat > README.md << 'EOF'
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
EOF

echo ""
echo "✅ 项目结构初始化完成！"
echo ""
echo "下一步："
echo "1. 激活虚拟环境：source venv/bin/activate"
echo "2. 安装依赖：pip install -r requirements.txt"
echo "3. 将你的 policy.yaml、glossary.yaml、suppliers.json 移动到 data/ 目录"
echo "4. 开始编写 expected.json（金路径断言）"
