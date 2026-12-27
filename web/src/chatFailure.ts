import { t as tr } from './i18n';
import { ApiError } from './api';
const labels: Record<string, string> = {
  minutes_quality_issue: tr('纪要包含旧版生成格式问题，请先更新纪要和导图'),
  minutes_not_ready: tr('纪要尚未就绪，请稍后再问'),
  chat_in_progress: tr('已有回答正在生成，请先停止或等待完成'),
  context_changed_retry: tr('问答上下文已更新，请刷新对话后再发送'),
  scope_changed_retry: tr('资料范围已变化，请确认范围后再发送'),
  legacy_conversation_read_only: tr('旧问答仅供查看，请返回当前会议对话'),
  llm_not_configured: tr('问答服务暂未配置'),
  chat_context_limit_start_new_conversation: tr('当前问答已达上下文上限，请清空上下文后再问'),
  not_found: tr('这条录音或对话已不可用'),
  invalid_citations: tr('回答引用校验未通过，已有内容保留'),
};
export function safeTraceValue(value: unknown) {
  return typeof value === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(value) ? value : undefined;
}
export function chatFailure(status: number, body: unknown) {
  const value = body as {
    error?: { code?: unknown; message?: unknown } | string;
    code?: unknown;
    detail?: unknown;
  };
  const error = typeof value?.error === 'object' && value.error ? value.error : null,
    code = safeTraceValue(
      error?.code || value?.code || (typeof value?.error === 'string' && value.error),
    );
  const message = typeof error?.message === 'string' ? error.message : undefined;
  return new ApiError(
    status,
    (code && labels[code]) ||
      message ||
      (
        {
          401: tr('登录已过期，请重新登录'),
          403: tr('当前账号没有访问权限'),
          404: tr('这条录音或对话已不可用'),
          409: tr('对话状态已改变，请刷新后再试'),
          413: tr('当前资料超过问答长度限制'),
          422: tr('提交内容不符合问答接口要求'),
          429: tr('请求较多，请稍后再试'),
          500: tr('问答服务处理异常，当前问题已保留'),
          502: tr('模型连接异常，当前问题已保留'),
          503: tr('问答服务暂不可用'),
        } as Record<number, string>
      )[status] ||
      tr('问答请求未受理（HTTP {0}）', status),
    code,
  );
}
