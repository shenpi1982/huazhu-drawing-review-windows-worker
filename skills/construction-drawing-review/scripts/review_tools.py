#!/usr/bin/env python3
"""Local construction drawing review support; no automatic engineering judgments."""
import argparse
import json
import sys
import time
from pathlib import Path
from _review_common import TOOL_VERSION, MODES, ReviewError, append_metric, write_json


def parser():
    main=argparse.ArgumentParser(description='施工图校审资料、底稿、报告与复审辅助工具；不替代读图判断。')
    main.add_argument('--version',action='version',version=TOOL_VERSION)
    sub=main.add_subparsers(dest='command',required=True)
    cad=sub.add_parser('cad-index',help='用 Core Console 在 DWG 副本上原生回读布局、实体、句柄与参照')
    cad.add_argument('--dwg',required=True);cad.add_argument('--work-dir',required=True)
    cad.add_argument('--version-id');cad.add_argument('--console')
    cad.add_argument('--standalone',action='store_true',help='网站送审：识别未绑定外参及未解析的天正对象')
    cad.add_argument('--support-dir',action='append',default=[],help='项目或已安装专业字体目录，可重复指定')
    plot=sub.add_parser('cad-plot',help='用 Core Console 按核实的布局或模型图框原生打印 PDF')
    plot.add_argument('--index',required=True);plot.add_argument('--sheets',required=True)
    plot.add_argument('--work-dir',required=True);plot.add_argument('--console')
    prep=sub.add_parser('prepare',help='锁定来源、逐页提取渲染及缓存续跑')
    prep.add_argument('--input',required=True);prep.add_argument('--work-dir',required=True);prep.add_argument('--project',required=True)
    prep.add_argument('--project-id');prep.add_argument('--mode',choices=MODES,default='仅错漏碰缺')
    prep.add_argument('--scope',nargs='*');prep.add_argument('--rules-version',default='coordination-v1')
    prep.add_argument('--scale',type=float,default=1.5);prep.add_argument('--cache-dir');prep.add_argument('--max-pages',type=int)
    merge=sub.add_parser('merge',help='按来源指纹整合分组底稿，主审确认候选合并')
    merge.add_argument('--manifest',required=True);merge.add_argument('--parts',required=True,nargs='+')
    merge.add_argument('--output',required=True);merge.add_argument('--legacy-source-manifest');merge.add_argument('--decisions')
    report=sub.add_parser('report',help='生成中文证据PDF、CSV及版本绑定报告清单')
    report.add_argument('--review',required=True);report.add_argument('--output-dir',required=True)
    report.add_argument('--font');report.add_argument('--previous-qa');report.add_argument('--title')
    valid=sub.add_parser('validate',help='分开核验数据一致、覆盖闭合、问题关闭和视觉QA')
    valid.add_argument('--review',required=True);valid.add_argument('--report-manifest');valid.add_argument('--qa');valid.add_argument('--output')
    comp=sub.add_parser('compare',help='新旧批次图页匹配及保守关联复核队列')
    comp.add_argument('--old-review',required=True);comp.add_argument('--new-manifest',required=True)
    comp.add_argument('--output',required=True);comp.add_argument('--mapping')
    return main


def main(argv=None):
    args=parser().parse_args(argv);started=time.perf_counter()
    destination=Path(getattr(args,'work_dir',None) or getattr(args,'output_dir',None) or (Path(args.output).parent if getattr(args,'output',None) else Path(args.review).resolve().parent))
    try:
        exit_code=0
        if args.command=='cad-index':
            from _review_cad import index_dwg
            result=index_dwg(args.dwg,args.work_dir,args.version_id,args.console,args.support_dir,args.standalone)
        elif args.command=='cad-plot':
            from _review_cad import plot_dwg
            result=plot_dwg(args.index,args.sheets,args.work_dir,args.console)
        elif args.command=='prepare':
            from _review_prepare import prepare
            result=prepare(args.input,args.work_dir,args.project,mode=args.mode,scope=args.scope,rules_version=args.rules_version,
                           scale=args.scale,cache_dir=args.cache_dir,max_pages=args.max_pages,project_id=args.project_id)
            exit_code=0 if result.get('complete') or result.get('metrics',{}).get('interrupted') else 1
        elif args.command=='merge':
            from _review_records import merge_reviews
            result=merge_reviews(args.manifest,args.parts,args.output,args.legacy_source_manifest,args.decisions)
        elif args.command=='report':
            from _review_validate import validate_review
            preflight=validate_review(args.review)
            if not preflight['data_consistent']:
                raise ReviewError('底稿数据不一致，先执行validate修正: '+json.dumps(preflight['errors'][:8],ensure_ascii=False))
            from _review_report import build_report
            result=build_report(args.review,args.output_dir,font_path=args.font,previous_qa=args.previous_qa,title=args.title)
        elif args.command=='validate':
            from _review_validate import validate_review
            detail=validate_review(args.review,args.report_manifest,args.qa,args.output)
            result={k:detail[k] for k in ('data_consistent','coverage_closed','issues_closed','visual_qa_complete','summary','metrics') if k in detail}
            result.update(errors=detail['errors'],warnings=detail['warnings'])
            if args.output:result['validation_path']=str(Path(args.output).resolve())
            exit_code=0 if detail['data_consistent'] else 1
        else:
            from _review_records import compare_reviews
            detail=compare_reviews(args.old_review,args.new_manifest,args.output,args.mapping)
            result={'comparison_path':str(Path(args.output).resolve()),'metrics':detail['metrics'],
                    'context_changed':detail['context_changed'],'pending_page_mappings':len(detail['unmapped_old_pages'])}
        if args.command!='validate' or args.output:
            append_metric(destination,args.command,dict(result.get('metrics',{}),success=exit_code==0),started)
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))
        return exit_code
    except KeyboardInterrupt:
        if args.command!='validate' or args.output:append_metric(destination,args.command,{'success':False,'interrupted':True},started)
        print(json.dumps({'error':'操作中断；保留已写入的逐页断点，请用同批参数恢复。'},ensure_ascii=False),file=sys.stderr)
        return 130
    except (ReviewError,OSError,ValueError,KeyError,ImportError) as exc:
        if args.command not in ('cad-index','cad-plot') and (args.command!='validate' or args.output):append_metric(destination,args.command,{'success':False,'error':str(exc)},started)
        print(json.dumps({'error':str(exc),'command':args.command},ensure_ascii=False),file=sys.stderr)
        return 2


if __name__=='__main__':
    sys.exit(main())
