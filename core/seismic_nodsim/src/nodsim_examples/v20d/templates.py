"""Generate blank field input CSV and Excel templates."""
import argparse,csv
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

FIELDS={'production':['date','interval_start','well','oil','oil_sigma','water','water_sigma','gas','gas_sigma','unit'],
        'injection':['date','well','status','fluid','rate','unit','bhp_limit','bhp_limit_unit'],
        'pressure':['date','well','node','kind','value','sigma','unit'],
        'controls':['date','well','mode','target','unit','bhp_limit','bhp_limit_unit','reference_depth_m'],
        'pvt':['phase','key','value','pressure','pressure_unit','rs_rv','B','mu_cP'],
        'relperm':['medium','rock_cr','swc','sor','sgr','krw_end','kro_end','krg_end','nw','no','ng','pcow_mpa','pcgo_mpa'],
        'initial':['node','pressure','pressure_unit','sw','sg','rs_fraction'],
        'inversion':['name','kind','id','lower','upper','log_std']}


def generate(root):
    root.mkdir(exist_ok=True,parents=True)
    book=Workbook(); notes=book.active; notes.title='说明'
    notes.append(['用途','填写规则'])
    notes.append(['日期','ISO yyyy-mm-dd 或 Excel 真日期。日报 date 为统计区间右端点。'])
    notes.append(['井名','使用冻结网络的正式井名。'])
    notes.append(['生产与压力','观测量和标准差采用相同单位。压力 kind 为 bhp 或 pressure。'])
    notes.append(['注入和制度','每口井同一时刻只能有一条有效控制。关井时 mode 为 shut。'])
    notes.append(['PVT','oil/gas 按分支填写。water/densities 采用 key 与 value。'])
    notes.append(['相渗','填写与冻结 Solver 公式一致的 Corey/Stone-II 型拟合系数。'])
    notes.append(['反演','每个对象 ID 单独一行，组名称与上下限重复。'])
    notes.column_dimensions['A'].width=24; notes.column_dimensions['B'].width=84
    for sheet_name,headers in FIELDS.items():
        with (root/f'{sheet_name}.csv').open('w',encoding='utf-8-sig',newline='') as stream:
            csv.writer(stream).writerow(headers)
        ws=book.create_sheet(sheet_name); ws.append(headers); ws.freeze_panes='A2'; ws.auto_filter.ref=ws.dimensions
        for i,k in enumerate(headers,1): ws.column_dimensions[get_column_letter(i)].width=max(16,len(k)+6)
    for ws in book:
        for cell in ws[1]:
            cell.fill=PatternFill('solid',fgColor='283C63'); cell.font=Font(name='Microsoft YaHei',bold=True,color='FFFFFF')
    book.save(root/'NODSIM_现场数据模板.xlsx')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__); parser.add_argument('output',type=Path); args=parser.parse_args(); generate(args.output)
