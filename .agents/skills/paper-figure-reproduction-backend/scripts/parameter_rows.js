const raw = pre.textContent;
let data;
if (pre.hasAttribute('data-parameter-rows')) {
  const rows = JSON.parse(pre.dataset.parameterRows);
  const columns = zh ? ['参数', '默认值', '说明'] : ['parameter', 'default', 'meaning'];
  data = {columns, rows};
} else {
  data = omicsforgeParseParameterTable(raw);
}
