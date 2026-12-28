// A stand-in for "fava-dashboards" in the render check. A table and a chart stay plain elements, so that their props
// are data: the check reads the `spec` of a chart as it reads the result of an echarts panel.
export const TablePanel = "TablePanel";
export const EChartsPanel = "EChartsPanel";
export const defineConfig = (config) => config;
