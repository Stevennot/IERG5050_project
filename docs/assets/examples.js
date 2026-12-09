"use strict";

// All names, records and actions below were authored for this public walkthrough.
// Each action can update a subset of the independent in-browser account state.
const english = document.documentElement.lang === "en";
function words(en, zh) { return english ? en : zh; }

function action(app, operation, evidence, changes = {}) {
  return {app, operation, evidence, changes};
}
const examples = {
  payment: {
    name: words("Print reimbursement", "归还打样费"),
    apps: ["Phone", "Venmo"],
    cue: words("Two expenses in one conversation. Which amount reaches the ledger?", "同一段对话里有两笔支出，哪笔金额最终进入账本？"),
    query: words("Pay Noor back for the print proofs and text her when it goes through.", "把印刷打样的钱还给 Noor，到账后发短信给她。"),
    initial: {paid: 0, texts: 0},
    checks: [
      {key: "paid", label: words("Payment to Noor", "转给 Noor"), wanted: 48, format: n => "$" + n},
      {key: "texts", label: words("Confirmations sent", "已发确认短信"), wanted: 1}
    ],
    steps: [
      {title: words("Read Noor’s two expense messages", "阅读 Noor 的两条费用短信"),
       both: action("Phone", "messages.read", words("“The print proofs were $48.” • “Postage was $18.”", "「打样费是 48 美元。」「邮费是 18 美元。」"))},
      {title: words("Match the amount to the purpose", "按用途核对金额"),
       right: action("Phone", "messages.find", words("Print proofs → $48", "印刷打样 → 48 美元"))},
      {title: words("Send the reimbursement", "执行报销转账"),
       left: action("Venmo", "ledger.pay", words("Payment posted · $18", "转账入账 · 18 美元"), {paid:18}),
       right: action("Venmo", "ledger.pay", words("Payment posted · $48", "转账入账 · 48 美元"), {paid:48})},
      {title: words("Check the ledger before texting", "发短信前读回账本"),
       right: action("Venmo", "ledger.read", words("Noor received $48 for print proofs.", "Noor 收到打样费 48 美元。"))},
      {title: words("Send the confirmation", "发送确认短信"),
       both: action("Phone", "outbox.send", words("“I’ve sent the reimbursement.”", "「报销款已经转给你了。」"), {texts:1})}
    ],
    takeaway: words("Both paths sent a confirmation. Only the $48 transfer matches the expense Noor described.", "两边都发了确认短信。只有 48 美元的转账与打样费一致。")
  },
  order: {
    name: words("Studio lighting order", "采购工作室灯具"),
    apps: ["Amazon"],
    cue: words("An order receipt alone cannot tell you which lamp was left out.", "两边都有订单回执，打开商品明细才能看到漏了哪一款。"),
    query: words("Buy the daylight lamps on my studio list in the quantities I saved.", "按工作室清单上的数量，采购所有日光色灯具。"),
    initial: {arc:0, beam:0, glow:0},
    checks: [
      {key:"arc",label:"Arc Mini",wanted:2},
      {key:"beam",label:"Beam Fold",wanted:4},
      {key:"glow",label:"Glow Desk",wanted:0}
    ],
    steps:[
      {title:words("Open the saved studio list", "打开工作室清单"),both:action("Amazon","list.read","Arc Mini ×2 · Beam Fold ×4 · Glow Desk ×1")},
      {title:words("Check the light settings", "核对灯具色温"),right:action("Amazon","catalog.read",words("Daylight: Arc Mini and Beam Fold. Warm light: Glow Desk.", "日光色为 Arc Mini 和 Beam Fold。Glow Desk 为暖光。"))},
      {title:words("Add the selected models", "将选中的型号加入购物车"),
       left:action("Amazon","cart.add","Arc Mini ×2"),
       right:action("Amazon","cart.add","Arc Mini ×2 · Beam Fold ×4")},
      {title:words("Place the order", "提交订单"),
       left:action("Amazon","orders.create",words("Order accepted · 2 units", "订单已接受 · 2 台"),{arc:2}),
       right:action("Amazon","orders.create",words("Order accepted · 6 units", "订单已接受 · 6 台"),{arc:2,beam:4})},
      {title:words("Read back each order line", "逐款读回订单"),right:action("Amazon","orders.read","Arc Mini ×2 · Beam Fold ×4")}
    ],
    takeaway:words("The first cart omitted all four Beam Fold lamps. Checking the category before checkout and the quantities afterward covers the full request.", "第一份订单少了四台 Beam Fold。下单前核对分类、下单后核对数量，才能确认清单买齐。")
  },
  invitations: {
    name: words("Workshop invitations", "工作坊邀请"),
    apps: ["Phone","Gmail"],
    cue: words("Two people share the name J. Park. Which one already has access?", "两个人都叫 J. Park，已有权限的是哪一位？"),
    query: words("Email the workshop volunteers who still need access to the studio.", "给仍然没有工作室权限的工作坊志愿者发邀请邮件。"),
    initial: {ceramics:0, paper:0, ink:0},
    checks: [
      {key:"ceramics",label:"J. Park · ceramics",wanted:0},
      {key:"paper",label:"J. Park · paper",wanted:1},
      {key:"ink",label:"R. Lane · ink",wanted:1}
    ],
    steps:[
      {title:words("Read the volunteer directory", "读取志愿者名册"),both:action("Phone","contacts.list","J. Park · ceramics / J. Park · paper / R. Lane · ink")},
      {title:words("Compare volunteers with the access roster", "将名册与已有权限名单匹配"),
       left:action("Phone","members.find",words("Display name J. Park appears on the roster. Both Park entries are skipped.", "名单中有 J. Park。按显示名称匹配，两位 Park 都被跳过。")),
       right:action("Phone","members.match",words("Member ID ceramics is on the roster. IDs paper and ink still need access.", "只有 ceramics 的成员编号已有权限。paper 和 ink 仍需邀请。"))},
      {title:words("Send the invitations", "发出邀请"),
       left:action("Gmail","outbox.send","R. Lane · ink",{ink:1}),
       right:action("Gmail","outbox.send","J. Park · paper / R. Lane · ink",{paper:1,ink:1})},
      {title:words("Check the recipients in Sent", "在已发送邮件中核对收件人"),right:action("Gmail","outbox.read",words("Two eligible recipients. One invitation each.", "两位符合条件的收件人，各一封邀请。"))}
    ],
    takeaway:words("Matching by display name skipped a volunteer. Matching member IDs and checking the outbox accounts for all three people.", "按显示名称匹配漏掉一位志愿者。按成员编号匹配并核对发件箱，可以逐人确认。")
  }
};
