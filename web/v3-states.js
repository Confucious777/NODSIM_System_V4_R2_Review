const staleCodes = new Set(['ASSET_HASH','RESULT_INTEGRITY','CONFIG_STALE']);
const integrityCodes = new Set(['FIELD_REVIEW','SCIENTIFIC_MODEL','ARTIFACT']);

export function failureState(error) {
  const payload = error?.payload;
  const code = payload?.code ?? payload?.error?.code ?? payload?.error;
  if(code==='NO_DATA')return {state:'empty',title:'当前项目没有登记此类资料',status:'缺少数据'};
  if(code==='UNPUBLISHED')return {state:'uncomputed',title:'结果尚未发布',status:'未计算'};
  const staleRecord=error?.status===409&&integrityCodes.has(code)
    &&/摘要|SHA-256|校验失败/.test(error.message??'');
  if(staleCodes.has(code)||staleRecord) {
    return {state:'stale',title:'登记数据需要重新核验',status:'登记版本待核验'};
  }
  return {state:'failed',title:'资料读取失败',status:'读取失败'};
}

export function workState(body,status) {
  if(status==='待接入')return 'planned';
  if(status==='未计算')return 'uncomputed';
  if(status==='读取失败')return 'failed';
  return body?.classList?.contains('empty')?'empty':'ready';
}
