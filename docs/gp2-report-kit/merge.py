"""Merge the three GP2 working copies into a review draft. Requires python-docx."""
from pathlib import Path
import sys, re, json, io
from collections import defaultdict,Counter
from docx import Document
from docx.shared import Inches,Pt
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from docx.table import Table
from copy import deepcopy

root=Path(__file__).resolve().parent
spec=json.loads((root/'slots.json').read_text(encoding='utf8'))
people=['Fares','Mahmoud','Abdelrahman']
def require(ok,msg):
 if not ok:raise ValueError(msg)
def drop(x):
 if x.getparent() is not None:x.getparent().remove(x)
def scan(d,who=None):
 slots={};rows=defaultdict(list);fixed=[];current=None;marks=[];seq=[]
 require(not d._element.xpath('.//w:ins|.//w:del|.//w:moveFrom|.//w:moveTo'),'Resolve tracked changes first.')
 for p in d.paragraphs:
  t=p.text.strip()
  m=re.match(r'^<<(START|END) ([^>]+)>>',t)
  if m:
   typ,k=m.groups()
   require(k in spec and spec[k]['kind']!='row','Unknown ID '+k)
   if typ=='START':
    require(current is None and k not in slots,'Duplicate or nested '+k)
    current=k;slots[k]=[];seq.append(k)
   else:
    require(k==current,'Wrong end marker '+k);current=None
   marks.append(p);fixed.append(t);continue
  if p.style.name=='Writing assignment':
   if t.startswith('Writing master') or (who and t.startswith(who+'   /')):continue
   fixed.append(t);continue
  if current:
   require(not p._p.xpath('.//w:hyperlink|.//w:object|.//w:fldSimple|.//w:instrText|.//w:footnoteReference|.//w:endnoteReference'),'Use plain text, plain URLs and inline images only in '+current)
   slots[current].append(p)
  elif not p._p.xpath('.//w:fldChar|.//w:instrText') and not p.style.name.lower().startswith(('toc','table of figures')):fixed.append(t)
 require(not current,'Unclosed section '+str(current))
 require(set(slots)=={k for k,v in spec.items() if v['kind']!='row'},'Missing text or figure marker.')
 require(len(d.tables)==18,'Changed table count.')
 for i,tab in enumerate(d.tables):
  for j,row in enumerate(tab.rows):
   if i<3 or j==0:
    fixed.append(tuple(c.text.strip() for c in row.cells));continue
   vals=[c.text.strip() for c in row.cells]
   m=re.match(r'^\[([^\]]+)\](?:\s|$)',vals[0]);require(m,'Missing row tag in table '+str(i))
   k=m[1];require(k in spec and spec[k].get('table')==i,'Misplaced row '+k)
   require(len(vals)==len(spec[k]['columns']),'Column mismatch '+k)
   vals[0]=vals[0][m.end():].strip()
   rows[k].append(vals)
 require(set(rows)=={k for k,v in spec.items() if v['kind']=='row'},'Missing table row tag.')
 return slots,rows,(fixed,seq),marks
def content(ps):
 return [p.text.strip() for p in ps if p.text.strip()], [p.part.related_parts[b.get(qn('r:embed'))].blob for p in ps for b in p._p.xpath('.//a:blip')]
def collect(who,doc,master):
 slots,rows,fixed,_=scan(doc,who)
 bs,br,bf,_=master
 require(fixed==bf,who+' changed text outside the assigned fields or reordered markers.')
 data={};issues=[]
 for k,v in spec.items():
  isrow=v['kind']=='row'
  val=rows[k] if isrow else content(slots[k])
  if v['owner']!=who:
   require(val==(br[k] if isrow else content(bs[k])),who+' changed another writer’s field '+k)
   continue
  data[k]=val
  if isrow:
   if k=='RUN-M' and len(val)==1 and val[0][0]=='OMIT' and all(x in ('','…','OMIT') for x in val[0][1:]):continue
   if any(x in ('','…','...','OMIT') for row in val for x in row):issues.append(k+' missing cell')
   if k.startswith('LINK') or k.startswith('TC.1'):
    require(len(val)==1 and val[0][0]==br[k][0][0],'Fixed label changed in '+k)
   if any('[GAP' in x.upper() for row in val for x in row):issues.append(k+' unresolved gap')
  else:
   lines,images=val
   if v['kind']=='figure':
    if lines or len(images)!=1:issues.append(k+' replace the entire placeholder with one inline image')
   elif not lines or images or any(('Write here.' in x or '[GAP' in x.upper() or ('OMIT' in x and (k not in ['ACK-F','4.4-M'] or lines!=['OMIT']))) for x in lines):issues.append(k+' missing or invalid text')
 return data,issues
def render(d,base,data):
 slots,rows,_,marks=base
 abstract=' '.join(x for k in ['ABS-A','ABS-F','ABS-M'] for x in data[k][0])
 require(len(abstract.split())<=150,'Abstract exceeds 150 words.')
 omit=data['4.4-M'][0]==['OMIT']
 require(omit==(data['RUN-M'][0][0]=='OMIT'),'Section 4.4 and Appendix B must agree.')
 for tag in ['T3.1','T4.1','T5.1','T5.2']:
  ids=[r[int(tag=='T5.1')].strip() for k in data if k.startswith(tag+'-') for r in data[k]]
  if tag!='T5.1':require(len(set(ids))==len(ids),'Duplicate requirement in '+tag)
  if tag=='T3.1':req=set(ids)
  else:require(set(ids)==req,'Requirement IDs differ from Table 3.1 in '+tag)
 for k,ps in slots.items():
  lines,imgs=data[k]
  if k.startswith('ABS-'):lines=[abstract] if k=='ABS-A' else []
  if imgs:
   p=ps[0].insert_paragraph_before();p.alignment=1
   pic=p.add_run().add_picture(io.BytesIO(imgs[0]),width=Inches(5.85))
   if pic.height>Inches(6.3):
    pic.width=int(pic.width*Inches(6.3)/pic.height);pic.height=Inches(6.3)
   p.paragraph_format.keep_with_next=True
  elif lines!=['OMIT']:
   for line in lines:ps[0].insert_paragraph_before(line,style='Normal')
  for p in ps:drop(p._p)
 for p in list(d.paragraphs):
  if p.style.name in ['Template Guidance','Template Criterion','Writing assignment'] or (omit and p.text.startswith(('4.4 Machine Learning Tracking','Appendix B: MLflow Runs'))) or (p.text.startswith('ACKNOWLEDGEMENTS') and data['ACK-F'][0]==['OMIT']):drop(p._p)
 for i,t in list(enumerate(d.tables)):
  if i<2 or (i==17 and omit):drop(t._tbl);continue
  if i==2:continue
  for row in list(t.rows)[1:]:
   k=row.cells[0].text.split(']')[0][1:]
   for vals in data[k]:
    target=deepcopy(row._tr);row._tr.addprevious(target)
    for tc,x in zip(target.tc_lst,vals,strict=True):
     for child in list(tc):
      if child.tag!=qn('w:tcPr'):tc.remove(child)
     p=Paragraph(tc.add_p(),t._parent);p.paragraph_format.space_after=Pt(2);p.paragraph_format.line_spacing=1.05
     p.add_run(x).font.size=Pt(10)
   drop(row._tr)
 d.core_properties.title='INFERSCOPE review draft'
def main(folder):
 folder=Path(folder);d=Document(root/'Master.docx');base=scan(d);data={};issues=[]
 for who in people:
  vals,errors=collect(who,Document(folder/(who+'.docx')),base)
  data.update(vals);issues.extend(errors)
  print(who,len(vals),'IDs,',len(errors),'issues')
 require(not issues,'Unfinished fields:\n'+'\n'.join(issues))
 render(d,base,data)
 dest=folder/'Review.docx'
 require(not dest.exists(),'Review.docx already exists. Archive it first.')
 d.save(dest)
 print('Created',dest,'Check facts, GP1 coverage, references, signatures and page layout. Update fields in Word.')
if __name__=='__main__':
 try:main(sys.argv[1] if len(sys.argv)>1 else root)
 except Exception as e:sys.exit('STOP: '+str(e))
