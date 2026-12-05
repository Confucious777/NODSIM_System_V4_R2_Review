export const routes = [
    ['overview', '项目概览', true], ['seismic', '数据与地震属性', true], ['units', '基本单元提取', true],
    ['contacts', '连接关系查询', true], ['model', '三维模型工作台', true], ['reduction', '网络分块与降阶', true],
    ['simulation', '物理参数与正演', false], ['history', '历史拟合', false], ['dynamic', '动态分析与优化', true], ['jobs', '计算任务与成果', false]
];
export const checkIDs = {
    shell: ['S01', 'S24', 'S25', 'S26'], geometry: ['S05', 'S06', 'S26', 'S30'], camera: ['S06', 'S30'], layers: ['S06', 'S28'],
    picking: ['S06', 'S07', 'S08'], clip: ['S06'], seismic: ['S03', 'S27'], contacts: ['S08', 'S28'], units: ['S07', 'S28'],
    reduction: ['S11', 'S29'], gate: ['S14', 'S19', 'S20', 'S21', 'S22', 'S23'], dynamic: ['S27', 'S29'],
    jobs: ['S09', 'S10', 'S12', 'S13'], exports: ['S06', 'S13', 'S27']
};
