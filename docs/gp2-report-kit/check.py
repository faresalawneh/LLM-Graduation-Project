from merge import *
if len(sys.argv)!=2 or sys.argv[1] not in people:sys.exit('Use check.py with a first name.')
who=sys.argv[1]
try:
 data,issues=collect(who,Document(root/(who+'.docx')),scan(Document(root/'Master.docx')))
 print(who,len(data),'IDs checked.')
 if issues:sys.exit('Incomplete fields:\n'+'\n'.join(issues))
 print('Individual structure check passed. Team checks still required.')
except Exception as e:sys.exit('STOP: '+str(e))
