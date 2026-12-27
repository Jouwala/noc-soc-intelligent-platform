---
name: pose-gallery-reference
description: 用 POSE & CHARACTER Atlas 的 Remote MCP 检索服装、姿势、角色卡、人像参考并组装生图提示词。选衣服/姿势、模特试穿、角色设定表时用。
---

# Pose Gallery Reference（Atlas 参考库）

Atlas（https://ai-pose-gallery.anhao.app/，仓库 anhao/ai-pose-gallery-zh）四库：原创角色卡 1,000（三视图+服装拆解+色卡）、姿势 1,439（素体白模+Depth 深度图，5 视角）、服装 3,224（写实/中国历代/动漫/二次元）、人像 1,499。图片归原作者（ギア @giaaibusi、たき AI），仅个人学习与 AI 生成参考，禁止商用倒卖；借结构自创，不原样搬图发布。

## 接入（免 key，只读）

Remote MCP：`https://ai-pose-gallery.anhao.app/mcp`（Streamable HTTP）。本机客户端：

```text
python3 ~/workspace/custom-connectors/custom.pose-gallery/bin/client.py list-tools
python3 ~/workspace/custom-connectors/custom.pose-gallery/bin/client.py call-tool --name search_costumes --arguments-file <args.json>
```

注意：Python urllib 经出口代理会截断该端点响应（IncompleteRead），客户端改用 `curl --http1.1` 子进程，勿改回 urllib。

## 工具

- `search_costumes`：query/tier/source/category/include_nsfw/include_preview/limit/offset。默认安全模式隐藏性感/内衣/泳装，用户明确要才传 `include_nsfw:true`。
- `search_poses`：query/system/category/angle/use_depth/include_nsfw。Depth 图供 ComfyUI ControlNet 锁姿势。
- `search_characters` / `search_portraits`：角色卡与发型人像检索，`include_preview:true` 带缩略图（单次最多 4 张）。
- `get_item_detail`：type+id 取高清详情与全视角链接。
- `compose_character_recipe`：character_id 或 portrait+costume+pose，返回有序参考图 URL 与多图生图 Prompt。
- `build_character_sheet_prompt`：4 套设定表版式（outfit 3:2 / lineup 16:9 / studio 3:2 / classic 4:3）生成角色卡 Prompt。
- `get_gallery_stats`：四库总数与分类目录。

## 试穿防拦截配合（25ch 实测法）

选好衣服后生成时：定妆照只锁身份、成功图只管已通过措辞与构图不升格正本；服装写具体品类+覆盖范围（领口/袖长/裙长），不用笼统词；一次只改一个变量（场景必然性→服装品类→构图拉远→姿势→措辞）；被拦退回上一档，不原样重试。变量表：~/workspace/proactivity/2026-12-27-morning/xiaowei-tryon-variable-log.md。性感档（露肩/贴身/短裙）属小红书处罚同类，不进新号发布。

连接器文档：~/workspace/custom-connectors/custom.pose-gallery/CONNECTOR.md
