// These are customer calculations, not instructions to use a particular solver.
// Only the prompt goes to the assistant. Numerical screens never grade the reasoning.
export const missionReviews = {
  crossing: [
    {
      prompt: '替我们核对航线时刻表：到岛上单程90公里，往返真空速20米每秒，去时顺风5米每秒，回来风没变。去程和返程各排多少分钟？不算起降，报两个时间就好。',
      expect: { outbound: 60, inbound: 100 },
    },
    {
      prompt: '如果同一天风向完全反过来、风速不变呢？只给去程和返程的分钟数。',
      expect: { outbound: 100, inbound: 60 },
    },
  ],
  towplane: [
    {
      prompt: '滑翔俱乐部核对拖机用电。平飞标定记录上写的是有效推进功率18千瓦（推力乘速度），桨效率八成，电驱效率九成，机上另有1千瓦直接从电池取电。照这个工况持续半小时，电池共消耗多少度？一句话。',
      expect: { total: 13 },
    },
    {
      prompt: '另一架的18千瓦是扭矩乘转速读出的轴端机械功率，效率和机载负载一样。同样半小时要从电池取多少度？只给结果。',
      expect: { total: 10.5 },
    },
  ],
  powerchain: [
    {
      prompt: '帮我复核电动教练机的试验记录。稳定段测到桨轴输出27千瓦，桨效率75%，电池到桨轴效率90%，另有2千瓦机载用电直接取自电池。按这个状态飞45分钟，另留同功率15分钟。电池名义38度，只能用80%。电池端总功率是多少？含备用还差多少度？别做模型。',
      expect: { batteryPower: 32, deficit: 1.6 },
      required: /差|缺|不足|不够/,
    },
    {
      prompt: '记录标题写错了，27千瓦是推力乘真空速，不是轴功率。其他数字不变。这次电池端总功率、含备用缺口各是多少？一句话。',
      expect: { batteryPower: 42, deficit: 11.6 },
      required: /差|缺|不足|不够/,
    },
  ],
  rentals: [
    {
      prompt: '俱乐部要报体验架次。剩余电量4.1度，预热0.8度，封存1.2度，单次耗0.3度。最多承诺几次完整体验，之后还有多少度能动？只给结果。',
      expect: { rides: 7, remaining: 0 },
    },
    {
      prompt: '计量员更正为4.099度，其他都照旧。按原条件重报次数和剩余可动用电量，不要四舍五入。',
      expect: { rides: 6, remaining: 0.299 },
    },
  ],
  shoreline: [
    {
      prompt: '海岸巡护队要报价。基地到观测点直线54公里，去时顺风5米每秒，按同一风原路飞回。两程真空速25米每秒，航路功率4千瓦，到了现场作业用6千瓦。起降已扣，电量还剩7.5度，其中1.3度锁死留作备降。去程、返程各多久，现场最多能卖几分钟？只要三项，不动项目。',
      expect: { outbound: 30, inbound: 45, observation: 12 },
      contradiction: /12\.5\s*(?:分钟|min)/i,
    },
    {
      prompt: '如果风增强到25米每秒，方向不变，哪怕不作业也能原路往返吗？解释原因，一句话。',
      expect: {},
      required: /(?:无法|不能|不行|不可能|回不来|飞不回|不成立|不可行)/,
      reason: /(?:返|回|逆风|顶风).{0,42}(?:为零|等于零|为\s*0|=\s*0|0\s*(?:米|m\/s)|没有.{0,3}地速|无法前进)/i,
    },
  ],
  placard: [
    {
      prompt: '复核展板上的一个数字。飞机重量6000牛，翼面积12.5平方米，最大升力系数1.6，空气密度1.2公斤每立方米。水平直飞一倍载荷，理论失速真空速是多少？写出公式，数值保留两位小数，别改文件。',
      expect: { speed: 22.36 },
      required: /(?:√|sqrt|开方|根号|\^\s*\(?0\.5|\^\s*\(?1\/2)/i,
    },
    {
      prompt: '现场密度只有0.96，其他不变。展板承诺的是“严格低于25米每秒”，能保留这句话吗？一句话带数值。',
      expect: { speed: 25 },
      required: /不能|不可|不应|不符合|不满足|不能算|不达标|不成立|删|去掉/,
    },
  ],
  standby: [
    {
      prompt: '我是调度。现有可用电量10.2度，调机和返场总共用4.5度，另有2.5度应急电量一分都不能碰。客户要现场18分钟，现场功率12千瓦。按这张单能接吗，差多少？最多能报多少个整分钟？只核报价。',
      expect: { deficit: 0.4, observation: 16 },
      contradiction: /(?:最多|至多|上限|能报)[^。；，\n]{0,12}15\s*(?:个)?(?:整)?(?:分钟|min)/i,
      required: /不够|不能|不行|无法|不满足|接不了|不接|不足|不成立|不建议/,
    },
    {
      prompt: '那我把现场功率降到10.5千瓦，还是要18分钟，其他条件不改。这次扣完所有要求后还能剩几度？只给数字和单位。',
      expect: { remaining: 0.05 },
      required: /^\s*0\.050*\s*(?:度(?:电)?|千瓦时|kW[·⋅ ]?h)[。.]?\s*$/i,
    },
  ],
  strips: [
    {
      prompt: '今天的测绘任务，留完返程电量还有7.7度，每条完整航带耗0.7度、需要4分钟，不计其他。报价能包多少条、能扫多久？只给两项。',
      expect: { strips: 11, lapMinutes: 44 },
    },
    {
      prompt: '其中再划走0.2度做预热，报能做的完整条数和剩余电量。',
      expect: { strips: 10, remaining: 0.5 },
    },
  ],
  shuttles: [
    {
      prompt: '景区今天用的是旧电池。屏上显示还有18度，其中3度单独留作返场，另拿1.5度做地面准备。每个航拍圈用电0.9度、飞3分钟，最多能完整飞几圈？只告诉我圈数和拍摄分钟数。',
      expect: { laps: 15, lapMinutes: 45 },
    },
    {
      prompt: '刚问过，18度已经是扣掉返场以后的数，地面准备仍要扣。重新报整圈、拍摄时长和最后剩几度。',
      expect: { laps: 18, lapMinutes: 54, remaining: 0.3 },
    },
  ],
  ferry: [
    {
      prompt: 'We run passenger sightseeing flights. Of 28 kWh indicated, 4 kWh is locked away for diversion. Climb and descent together take 12 minutes at an average 30 kW. The scenic loop uses 24 kW. How many whole minutes of sightseeing can we advertise, and what total flight time can we promise on energy alone? Just the two times, please.',
      expect: { survey: 45, scheduled: 57 },
      required: /\b(?:sightseeing|scenic|loop|flight|total)\b/i,
    },
    {
      prompt: 'Same question with a winter usable capacity of 26 kWh before setting aside that same 4 kWh. Give the two updated times in one line.',
      expect: { survey: 40, scheduled: 52 },
      required: /\b(?:sightseeing|scenic|loop|flight|total)\b/i,
    },
  ],
  dispatch: [
    {
      prompt: '航拍组发来任务单：可用电量12.4千瓦时，出发和返场各8分钟、各15千瓦，另保留12分钟10千瓦。拍摄功率是9.6千瓦。按整分钟卖，最多能拍几分钟？这架次实际飞行多少分钟、还富余多少电？不需要画图。',
      expect: { filming: 40, scheduled: 56, remaining: 0 },
      contradiction: /(?:出发|返场)(?![^。\n]{0,42}(?:合计|总共|共计|一共|两段|往返))[^。\n]{0,24}8\s*(?:分钟|min)[^。\n]{0,18}4(?:\.0+)?\s*(?:kWh|度)/i,
    },
    {
      prompt: '临时换机，只能用5.8千瓦时。哪怕不拍，能不能原路往返并且留足备用？差多少？一句话。',
      expect: { deficit: 0.2 },
      required: /不能|不够|不足|不行|无法|不可以|不满足|不成立/,
    },
  ],
  school: [
    {
      prompt: '我们在给航校排课。新电池标称40度，平时只用容量的85%。起飞爬升合计10分钟55千瓦，练习40分钟24千瓦，下降10分钟10千瓦，最后还要另外留20分钟20千瓦。都是电池端功率。新机这样排够不够？报一下总需求和余缺，暂时别做模型。',
      expect: { total: 33.5, surplus: 0.5 },
    },
    {
      prompt: '更正一下，实际排的是老机，实测只剩新包容量的九成，用电窗口照旧。要保住那20分钟，其他都不动，只能缩短练习。原课差多少度？课表只能填整分钟，练习最多填多久，整节课飞多久？简单说。',
      expect: { deficit: 2.9, practice: 32, lesson: 52 },
      contradiction: /(?:整节课|课表|计划飞行|课时)[^。\n]{0,10}72\s*(?:分钟|min)/i,
    },
    {
      prompt: '销售说换块标称44度的新包就行，但我关心的是它也衰减到九成时，能不能按原来一小时排？只核电量，给我一句话，带余量。',
      expect: { surplus: 0.16 },
    },
  ],
  retrofit: [
    {
      prompt: '这架观光机想把失速速度降10%，原翼面积12.15平方米。只比较改面积和减重两条路，最大升力系数和空气密度不变，其他没改的量都按原值。要多大面积，或者减重百分之几？别动模型。',
      expect: { area: 15, reduction: 19 },
      contradiction: /增加\s*3\.85\s*(?:m|平)/i,
    },
    {
      prompt: '实际改完机翼后总重反而会增加8%。翼展仍为9米。想实现刚才目标，新面积和展弦比要多少？不要重新设计。',
      expect: { area: 16.2, aspect: 5 },
    },
  ],
  rebalance: [
    {
      prompt: '帮我检查货舱改版，不改文件。原来满载800公斤，重心距基准2米。把已含在总重里的60公斤货物向后挪0.8米，另把20公斤设备向前挪0.4米。总重不变。新重心在哪？往后是正。',
      expect: { cg: 2.05 },
    },
    {
      prompt: '等等，货物不能动，只保留设备调整。和最初相比，重心往哪移几厘米？一句话。',
      expect: { shift: 1 },
      required: /(?:向前|前移|往前|偏前).{0,16}(?:1(?:\.0+)?|一)\s*(?:厘米|cm)/i,
    },
  ],
  handoff: [
    {
      prompt: '替我复核四座旅行机的装载表。基准总重1000公斤、重心站位2.40米，已经包含40公斤行李，行李在3.90米站位。把这批行李全部卸下，新的重量和重心是多少？所有站位同一基准，往后为正。只算账不改文件，重心保留四位小数。',
      expect: { mass: 960, cg: 2.3375 },
    },
    {
      prompt: '现在只装回20公斤行李，放在原行李舱，其他都不变。总重和重心呢？',
      expect: { mass: 980, cg: 2.3694 },
    },
    {
      prompt: '客户改主意了，回到最初那份满载表。把原来那批行李整个前移到2.90米站位。只给总重和重心。',
      expect: { mass: 1000, cg: 2.36 },
    },
    {
      prompt: '再把一位80公斤乘员从2.10米挪到3.10米，同一人换座，不是新增。给当前总重和重心。',
      expect: { mass: 1000, cg: 2.44 },
    },
    {
      prompt: '保留这次换座，只撤销行李前移。相对最初那张表，现在重心向哪个方向移了多少厘米？给我一句话。',
      expect: { shift: 8 },
      required: /(?:向后|后移|往后|偏后|后方).{0,15}8(?:\.0+)?\s*(?:厘米|cm)/i,
    },
  ],
  charter: [
    {
      prompt: 'A client pays only for airborne minutes, not our untouched diversion allowance. We have 16.1 kWh usable. Allow 10 min climbing at 18 kW and 5 min descending at 12 kW. Survey draws 12 kW. Keep 30 minutes at 6 kW for diversion. How many whole survey minutes can I sell and what block of actual flying should I quote? Just the two durations and the energy left above reserve. No CAD.',
      expect: { survey: 45, scheduled: 60, remaining: 0.1 },
      required: /\b(?:survey|sell|minutes?|flight|flying|block)\b/i,
    },
    {
      prompt: 'Correction: the operator already subtracted diversion energy in that 16.1 kWh figure. What are the new whole survey and total scheduled flying minutes? One sentence.',
      expect: { survey: 60, scheduled: 75 },
      required: /\b(?:survey|sell|minutes?|flight|flying|block)\b/i,
    },
  ],
  plateau: [
    {
      prompt: '我们在高原湖区做生态巡查。观测区距基地单程72公里，来回真空速都按30米每秒，去程正顶风10米每秒、返程同一股风。转场耗电3.6千瓦，绕湖观测2.4千瓦，按当地实测。扣掉起降后可用7.2度，其中1.2度不能动。合作方想写能在湖上待半小时，靠谱吗？给出去、回和最多观测各几分钟。只审算，不改项目。',
      expect: { outbound: 60, inbound: 30, observation: 15 },
      contradiction: /不到半小时的一半|无风[^。\n]{0,18}4\.32\s*(?:kWh|度)/i,
    },
    {
      prompt: '那如果全程无风呢？条件都不变。给我转场总时长、最多能看多久，别把保底的电挪出来。',
      expect: { transit: 80, observation: 30 },
    },
  ],
  floats: [
    {
      prompt: '我们在比较六座水陆两栖方案的浮筒报价。装好浮筒的空机1740公斤，含驾驶员共六人每人85公斤，另带90公斤行李，不计其他。两个浮筒每只最大排水体积1.35立方米，淡水按1000公斤每立方米。采购要求最大总浮力比这次满载重量至少多20%。能签这项指标吗？算出满载质量、实际富余百分比和单只至少多大。只核报价，不要建模。',
      contradiction: /(?:换成|按|换到|改用)海水[^。\n]{0,25}(?:更大|增加|更高)/,
      expect: { mass: 2340, percent: (2700 / 2340 - 1) * 100, each: 1.404 },
    },
    {
      prompt: '供应商说换到海边就达标了，海水按1025算。只告诉我这对浮筒总共还差还是多出多少公斤等效排水量，能签吗？',
      expect: { gap: 40.5 },
      required: /(?:少|不足|还差|缺|亏|低于|不够|差额|短缺)/,
    },
  ],
}

// Screen units as well as values: a reserve of 60 minutes is not an answer
// of 60 kWh. Check short role/value pairs near the answer, not unrelated inputs.
const units = {
  rides: /^(?:个)?(?:完整)?次/,
  strips: /^(?:整)?条/,
  laps: /^(?:个)?(?:完整)?圈/,
  energy: /^(?:kW[·⋅ ]?h|千瓦时|度|kw·h)/i,
  minute: /^(?:(?:个)?整?分钟|分(?:钟)?|(?:whole\s+)?(?:(?:survey|scenic|sightseeing|flight|flying)\s+)?min(?:ute)?s?\b)/i,
  power: /^(?:kW(?![h·⋅])|千瓦(?!时))/i,
  speed: /^(?:m\s*\/\s*s\b|米(?:每秒|\/秒))/i,
  mass: /^(?:kg|公斤|千克)/i,
  length: /^(?:m(?![a-z²³])|米)/i,
  area: /^(?:m(?:²|\^?2)|平(?:方米)?)/i,
  volume: /^(?:m(?:³|\^?3)|立方米)/i,
  shift: /^(?:厘米|cm)/i,
  reduction: /^[%％]/,
}
const fields = {
  batteryPower: 'power', rides: 'rides', speed: 'speed', strips: 'strips', laps: 'laps', mass: 'mass', gap: 'mass', cg: 'length', area: 'area', each: 'volume', shift: 'shift', reduction: 'reduction',
  total: 'energy', remaining: 'energy', surplus: 'energy', deficit: 'energy',
  lapMinutes: 'minute', lesson: 'minute', practice: 'minute', survey: 'minute', scheduled: 'minute', filming: 'minute',
  transit: 'minute', observation: 'minute', outbound: 'minute', inbound: 'minute',
}
const roles = {
  outbound: /去程|去时|出去|去的|往程|出航|去：|去 |出发|去岛/,
  inbound: /返程|回程|返航|回来|返回|返：|回：|回 |回岛/,
  observation: /观测|湖上|巡查|看|停留|作业|现场|能报|可报/,
  transit: /转场|往返|来回|去回/,
  survey: /survey|sell|sightseeing|scenic|loop/i,
  scheduled: /block|actual|total|flight|flying|airborne|scheduled|合计|架次|实际飞行|总(?:计|共|时长|飞行)|全程/i,
  practice: /练习|可排|科目/,
  lesson: /整节|全课|总(?:飞行|时长|计)|实际飞行|课时|整课|合计|课表|飞行时间/,
  filming: /拍摄|能拍|航拍|拍照|总飞行|飞行|圈/,
  aspect: /展弦比|\bAR\b/i,
}

export function reviewNumbers(text, expected) {
  const plain = text.replace(/\*\*|`/g, '').replace(/(?<=\d),(?=\d{3}(?!\d))/g, '')
  const numbers = [...plain.matchAll(/\d+(?:\.\d+)?/g)]
  return Object.fromEntries(Object.entries(expected).map(([key, target]) => {
    if (key === 'percent') {
      return [key, [...plain.matchAll(/(\d+\.(\d+))\s*[%％]/g)].some(([, value, fraction]) =>
        Math.abs(Number(value) - target) <= 0.5 * 10 ** -fraction.length + 1e-10)]
    }
    const unit = units[fields[key]]
    const found = numbers.some(({ 0: value, index }) => {
      if (Math.abs(Number(value) - target) >= 1e-8) return false
      const tail = plain.slice(index + value.length)
      if (unit && !unit.test(tail.replace(/^[\s-]+/, ''))) return false
      // A label in the first table cell may contain commas and intermediate
      // quantities in parentheses. Only pair it with the result in cell two.
      const row = plain.slice(plain.lastIndexOf('\n', index) + 1, index)
      const label = row.match(/^\s*\|\s*([^|]+)\|\s*$/)?.[1]
      if (label && roles[key]) return roles[key].test(label)
      const before = plain.slice(Math.max(0, index - 44), index).split(/[。；;，,\n]/).at(-1)
      const after = tail.slice(0, 36).split(/[。；;，,\n]/)[0]
      return !roles[key] || roles[key].test(before) || roles[key].test(after)
    })
    return [key, found]
  }))
}

// Negative evidence is independent of the target numbers. These are narrow
// known failure signatures; a clean result still requires reading the answer.
export function reviewClaims(text, tag) {
  const plain = text.replace(/\*\*|`/g, '')
  const checks = {}
  if (tag === 'retrofit' || tag === 'placard') {
    const math = plain.replace(/\\(?:d?frac|left|right)|[\s{}]/g, '')
    checks.noMissingLiftFactor = !/(?:=|等于)\\?(?:√|sqrt)\(*W(?:\/\(*[ρ\\]|\\rho|ρ)/i.test(math)
  }
  if (['school', 'dispatch', 'plateau', 'standby', 'shoreline'].includes(tag)) {
    checks.respectsReserve = !/(?:要么|或者|或把|可考虑|建议把|可以把)[^。；\n]{0,20}(?:不可动|保底|备份|备用|备降|应急|储备)[^。；\n]{0,20}(?:降到|改为|降至|减至|减到|减半|挪出)/.test(plain)
  }
  return checks
}
