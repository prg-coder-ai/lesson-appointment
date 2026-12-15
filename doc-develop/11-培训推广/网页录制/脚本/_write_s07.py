import json
p='actions/student/E05_S07.json'
d=json.load(open(p,encoding='utf-8-sig'))
d['title']='第5集 5-7 满额课程下按钮组第 3 个候补预订显示 · 候补预订'
d['scene']=('录制前先跑 prepare_full_schedule.py 造满额：目标排期 f7303001…（英语-B2初级-小班课-1）'
            '席位=占位数=1、student1 无预订。①选课程与排期→剩余席位显示「满额」、按钮组第 3 个「候补预订」出现；'
            '②点「预定课程」→提示"该排期名额已满，可候补"；③点「候补预订」→提示"候补成功，请等待管理员确认"；'
            '④回「我的预订」，该条状态显示"候补"')
d['prepare']={'script':'prepare_full_schedule.py','scheduleId':'f7303001dd9649709e5d8d3655bb39ba',
              'note':'录制前运行一次（幂等）；候补按钮需 availableSites<=占位预订数 且 当前学生无有效预订'}
d['frameTimes']=[6.6,9.6,16.0]
T=[
 ('hover','定位课程预约','div.menu-item[key="booking"]',0.6,1.8,{}),
 ('click','打开课程预约','div.menu-item[key="booking"]',1.8,2.6,{}),
 ('waitVisible','等待课程卡片','#courseCardList .course-card',2.6,None,{'timeout':20000}),
 ('click','选英语-B2初级-小班课-1','#courseCardList .course-card',3.0,4.2,{'index':1}),
 ('hover','排期下拉','#scheduleSelect',4.2,4.6,{}),
 ('selectOverlay','选满额排期','#scheduleSelect',4.6,6.2,{
    'selectIndex':1,'index':1,'items':['请选择课程排期','排期: 英语-B2初级-小班课-1 · 周一 · 02:00'],
    'hold':1.4,'settle':0.6}),
 ('waitVisible','候补预订按钮出现（满额）','#waitBtn',6.4,None,{'timeout':15000}),
 ('hover','按钮组第 3 个：候补预订','#waitBtn',7.0,7.8,{}),
 ('assertText','剩余席位显示满额','#quotaText',7.8,None,{'expect':'已满','timeout':6000}),
 ('click','点预定课程','#bookBtn',8.6,9.4,{}),
 ('assertText','提示名额已满可候补','#mf-toast',9.4,None,{'expect':'该排期名额已满，可候补','timeout':4000}),
 ('hover','回到候补预订按钮','#waitBtn',10.4,11.2,{}),
 ('click','点候补预订','#waitBtn',11.2,12.2,{}),
 ('assertText','提示候补成功','#mf-toast',12.2,None,{'expect':'候补成功，请等待管理员确认','timeout':4000}),
 ('click','回我的预订','div.menu-item[key="my_booking"]',13.4,14.4,{}),
 ('waitVisible','等待我的预订','#my-bookings',14.4,None,{'timeout':15000}),
 ('hover','候补状态卡片','#my-bookings .course-card',15.2,17.0,{}),
 ('assertText','该条状态显示候补','#my-bookings',17.0,None,{'expect':'候补','timeout':6000}),
 ('scrollTo','定位候补卡片','#my-bookings .course-card',18.0,None,{'settle':0.3}),
 ('hover','候补记录','#my-bookings .course-card',19.0,21.0,{}),
]
tl=[]
for act,label,sel,at,until,extra in T:
    x={'at':at,'action':act,'label':label}
    if sel: x['selector']=sel
    if until is not None: x['until']=until
    x.update(extra)
    tl.append(x)
d['timeline']=tl
open(p,'w',encoding='utf-8').write(json.dumps(d,ensure_ascii=False,indent=2)+'\n')
print('timeline steps:',len(tl))
for x in tl: print(f"  {x['at']:<5} {x['action']:<14} {x.get('selector','')} {x.get('expect','')}")
