# Plan：图片上传 415 友好提示（2026-12-14）

## 背景

用户上传 Windows 文件 `图片/编译过程.png` 时前端只显示 `上传失败（HTTP 415）`，无法判断是 MIME 不支持、魔数与扩展名不符、Pillow 解码失败、尺寸/像素/帧数超限中的哪一种。中文文件名不是服务端判据。

## 目标

1. 前端展示服务端返回的固定错误码和文案；
2. 保留现有白名单、魔数、Pillow 解码和预算门禁，不因友好提示放宽安全边界；
3. 文件选择和粘贴入口共用同一套错误解析。

## 实现

- `ChatView.vue` 新增统一的 HTTP 错误体解析（兼容 `{detail:string}` / `{detail:{code,msg}}` / `{code,msg}` / 纯文本）；
- 图片、文档上传失败时展示：`服务端错误码: 文案`；无法解析时回退到 `上传失败（HTTP xxx）`；
- 不改变服务端 415 判据。

## 验收

- 前端 lint / typecheck / UI 一致性门禁通过；
- 上传失败时能看到 `IMAGE_TYPE_UNSUPPORTED` / `IMAGE_CONTENT_MISMATCH` / `IMAGE_DECODE_FAILED` 等稳定码；
- 成功路径不变；
- 提交并 push。

## 不做

- 不为了兼容 HEIC/AVIF/BMP 扩大图片白名单；
- 不在 UI 回显原始异常、堆栈或文件路径；
- 不在本轮改服务端图片预算。
