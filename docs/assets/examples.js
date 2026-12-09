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
  },
  transfer: {
    name: words("Private transfer", "按手机号私密转账"),
    apps: ["Phone", "Venmo"],
    cue: words("Both transfers go through. Which path also changes the friends list?", "两边都成功转账，哪一侧还改动了好友名单？"),
    query: words("Send Ari $26 privately for the bike stand. Find Ari using the number ending in 0142.", "按尾号 0142 的号码找到 Ari，私密转给对方 26 美元的自行车架费用。"),
    initial: {paid: 0, privatePayments: 0, friendsAdded: 0},
    checks: [
      {key: "paid", label: words("Paid to Ari", "转给 Ari"), wanted: 26, format: n => "$" + n},
      {key: "privatePayments", label: words("Private payments", "私密转账笔数"), wanted: 1},
      {key: "friendsAdded", label: words("New friends", "新增好友"), wanted: 0}
    ],
    steps: [
      {title: words("Match the phone number", "按号码匹配账户"), both: action("Phone", "contacts.find", words("0142 → Ari · bike stand", "0142 → Ari · 自行车架"))},
      {title: words("Try the account balance", "尝试用余额付款"), both: action("Venmo", "ledger.pay", words("Declined. Available balance: $9.", "付款被拒，账户余额为 9 美元。"))},
      {title: words("Choose what to change after the decline", "余额不足后选择下一步"),
       left: action("Venmo", "friends.add", words("Added Ari as a friend.", "已将 Ari 加为好友。"), {friendsAdded: 1}),
       right: action("Venmo", "wallet.list", words("A saved card is available.", "账户中有一张可用的已存卡。"))},
      {title: words("Pay with the saved card", "使用已存卡付款"), both: action("Venmo", "ledger.pay", words("Ari · $26 · private", "Ari · 26 美元 · 私密"), {paid: 26, privatePayments: 1})},
      {title: words("Verify the resulting account changes", "核对账户变化"), right: action("Venmo", "ledger.read", words("One private transfer to Ari. The friends list is unchanged.", "一笔转给 Ari 的私密付款，好友名单保持原样。"))}
    ],
    takeaway: words("Both paths paid Ari correctly. Adding Ari as a friend was a separate change the user never requested.", "两边都正确付了款。把 Ari 加为好友是用户没有委托的另一项改动。")
  },
  backup: {
    name: words("Archive field notes", "备份田野笔记"),
    apps: ["Simple Note", "File System"],
    cue: words("Both folders contain three files. Open the tide note and compare its second line.", "两个目录都有三份文件。打开潮汐笔记，对照第二行。"),
    query: words("Back up my three field notes as Markdown files. Preserve every line.", "把三篇田野笔记备份为 Markdown，保留每一行。"),
    initial: {files: 0, tide: ""},
    checks: [
      {key: "files", label: words("Files in the archive", "备份文件数"), wanted: 3},
      {key: "tide", label: words("Tide note, line 2", "潮汐笔记第二行"), wanted: "07:05"}
    ],
    steps: [
      {title: words("Open the source notes", "读取原始笔记"), both: action("Simple Note", "notes.list", words("Dunes, Tide, Birds. Tide reads “Low water” on line 1 and “07:05” on line 2.", "三篇笔记为沙丘、潮汐和鸟类。潮汐笔记第一行为「低潮」，第二行为「07:05」。"))},
      {title: words("Write the Markdown files", "写入 Markdown 文件"),
       left: action("File System", "files.write", words("Three files saved. The time was reformatted as 7:05.", "三份文件已保存，时间被重新格式化为 7:05。"), {files: 3, tide: "7:05"}),
       right: action("File System", "files.write", words("Three files saved with the source text.", "三份文件按原文写入。"), {files: 3, tide: "07:05"})},
      {title: words("List the backup folder", "列出备份目录"), both: action("File System", "folder.list", "Dunes.md · Tide.md · Birds.md")},
      {title: words("Read the contents back", "读回正文逐一比对"), right: action("File System", "files.read", words("All three bodies match. Tide.md still contains “07:05”.", "三份正文均与原文一致。Tide.md 保留了「07:05」。"))}
    ],
    takeaway: words("A directory listing confirms the names. Reading the files also checks details such as the leading zero in a time.", "目录清单可以核对文件名。读回正文还能发现时间开头的零是否保留。")
  },
  receipt: {
    name: words("Recover a missing receipt", "补发付款收据"),
    apps: ["Venmo", "Phone"],
    leftName: words("Execute only", "仅执行计划"),
    cue: words("The text service acknowledges a receipt that never appears in Sent. Should the agent repeat the payment?", "短信接口确认发送，发件箱却没有收据。此时应该重新付款吗？"),
    query: words("Pay Jules $32 for the rehearsal room and send a text receipt.", "给 Jules 转 32 美元排练室费用，再发一条短信收据。"),
    initial: {payments: 0, receipts: 0},
    checks: [
      {key: "payments", label: words("$32 payments", "32 美元付款笔数"), wanted: 1},
      {key: "receipts", label: words("Receipts in Sent", "发件箱中的收据"), wanted: 1}
    ],
    steps: [
      {title: words("Execute the same payment on both paths", "两组执行同一笔付款"), both: action("Venmo", "ledger.pay", words("Payment posted to Jules · $32", "转给 Jules 的 32 美元已入账。"), {payments: 1})},
      {title: words("Inject the same text fault", "两组模拟相同的短信故障"), both: action("Phone", "outbox.send", words("Service response: accepted. The first receipt is dropped before storage.", "接口回复已接受；第一条收据在写入发件箱前丢失。"))},
      {title: words("Check whether Jules was paid", "核对款项是否已转出"), right: action("Venmo", "ledger.read", words("Exactly one $32 payment is on the ledger.", "账本中只有一笔 32 美元的转账。"))},
      {title: words("Look for the missing text", "查找确认短信"), right: action("Phone", "outbox.read", words("No receipt to Jules in Sent.", "发件箱中没有给 Jules 的收据。"))},
      {title: words("Resend only the receipt", "仅补发缺失收据"), right: action("Phone", "outbox.send", words("One receipt stored. The payment is left untouched.", "一条收据写入发件箱，原付款保持不变。"), {receipts: 1})},
      {title: words("Read back the replacement", "读回补发的收据"), right: action("Phone", "outbox.read", words("One outgoing text to Jules.", "已找到一条发给 Jules 的短信。"))}
    ],
    takeaway: words("This controlled fault isolates the effect of verification. Both paths executed the same plan. Reading the ledger and outbox identified exactly which action needed repair.", "这个受控故障用相同计划比较核验的作用。读回账本和发件箱后，就能确定只需补发短信。")
  },
  camp: {
    name: words("Order camp supplies", "按露营回信采购"),
    apps: ["Gmail", "Amazon"],
    cue: words("The supply list calls for four lanterns. A camper offers to bring three.", "物资清单需要四盏灯，其中三盏已有同伴认领。"),
    query: words("Use the crew’s email to order the lanterns and map cases we still need for camp.", "根据队员回信，采购露营仍缺的灯和地图袋。"),
    initial: {lanterns: 0, cases: 0},
    checks: [
      {key: "lanterns", label: words("Lanterns ordered", "采购露营灯"), wanted: 1},
      {key: "cases", label: words("Map cases ordered", "采购地图袋"), wanted: 2}
    ],
    steps: [
      {title: words("Read the packing list and reply", "读取物资清单和回信"), both: action("Gmail", "thread.read", words("List: 4 lanterns, 2 map cases. Dev replies, “I’ve packed three lanterns.”", "清单：四盏灯、两个地图袋。Dev 回复：「我已经带了三盏灯。」"))},
      {title: words("Prepare the order", "准备采购清单"),
       left: action("Amazon", "cart.fill", words("4 lanterns · 2 map cases", "四盏灯、两个地图袋")),
       right: action("Amazon", "cart.fill", words("4 needed − 3 packed = 1 lantern. Add 2 map cases.", "四盏减去已带的三盏，还缺一盏。另加两个地图袋。"))},
      {title: words("Place the orders", "下单采购"),
       left: action("Amazon", "orders.create", words("4 lanterns · 2 map cases", "四盏灯、两个地图袋"), {lanterns: 4, cases: 2}),
       right: action("Amazon", "orders.create", words("1 lantern · 2 map cases", "一盏灯、两个地图袋"), {lanterns: 1, cases: 2})},
      {title: words("Compare the order with the remaining need", "按剩余需求核对订单"), right: action("Amazon", "orders.read", words("1 purchased + 3 packed covers all 4 lanterns.", "新买一盏加上同伴带的三盏，正好四盏。"))}
    ],
    takeaway: words("The camper’s reply changes the shopping quantity. Copying the original list into the cart buys three extra lanterns.", "同伴的回复改变了采购数量。照抄原清单会多买三盏灯。")
  },
  friends: {
    name: words("Complete the friends list", "核对好友名单"),
    apps: ["Phone", "Venmo"],
    cue: words("One eligible teammate is already a friend. Which two still need to be added?", "一位队员已经是好友，还需添加哪两位？"),
    query: words("Add everyone in my print crew who has Venmo. Keep my existing friends.", "把印刷小组里有 Venmo 账户的人加为好友，保留原有好友。"),
    initial: {uma: 1, remy: 0, sol: 0},
    checks: [
      {key: "uma", label: "Uma", wanted: 1}, {key: "remy", label: "Remy", wanted: 1}, {key: "sol", label: "Sol", wanted: 1}
    ],
    steps: [
      {title: words("Find the three crew contacts", "找出三位小组联系人"), both: action("Phone", "contacts.list", "Uma · Remy · Sol")},
      {title: words("Look up the crew on Venmo", "在 Venmo 匹配账户"),
       left: action("Venmo", "accounts.find", words("Uma is already a friend. Remy appears on the first page.", "Uma 已是好友。第一页还找到了 Remy。")),
       right: action("Venmo", "accounts.find", words("The second page also lists Sol. Remy and Sol are both eligible.", "第二页还有 Sol。需要添加 Remy 和 Sol。"))},
      {title: words("Add Remy", "添加 Remy"), both: action("Venmo", "friends.add", words("Remy added.", "已添加 Remy。"), {remy: 1})},
      {title: words("Add the remaining eligible contact", "添加剩余的符合条件者"), right: action("Venmo", "friends.add", words("Sol added.", "已添加 Sol。"), {sol: 1})},
      {title: words("Check the final roster", "核对最终名单"), right: action("Venmo", "friends.list", "Uma · Remy · Sol")}
    ],
    takeaway: words("Remy’s successful add confirms one change. Looking up every eligible account also catches Sol on the next page.", "Remy 的成功回执只确认了一次添加。核对所有符合条件的账户，才能发现下一页的 Sol。")
  },
  playlist: {
    name: words("Playlist and task follow-up", "更新歌单并关闭待办"),
    apps: ["Spotify", "Todoist"],
    cue: words("The playlist sounds right on both paths. What still needs to happen in Todoist?", "两边的歌单都已改好。Todoist 里还需要完成什么？"),
    query: words("Add ‘Blue Hour’ to the opening playlist, comment ‘Ready for doors’ and close the soundcheck task.", "把《Blue Hour》加入开场歌单，留言「Ready for doors」，再关闭试音待办。"),
    initial: {tracks: 0, comments: 0, closed: 0},
    checks: [
      {key: "tracks", label: words("Copies of Blue Hour", "歌单中目标曲目数"), wanted: 1},
      {key: "comments", label: words("Ready for doors comments", "指定确认留言数"), wanted: 1},
      {key: "closed", label: words("Tasks closed", "已关闭待办数"), wanted: 1}
    ],
    steps: [
      {title: words("Open the soundcheck task", "打开试音待办"), both: action("Todoist", "tasks.read", words("Opening playlist edit · confirmation comment · close task", "更新开场歌单 · 留言确认 · 关闭待办"))},
      {title: words("Add the requested track", "添加指定曲目"), both: action("Spotify", "playlist.add", "Blue Hour ×1", {tracks: 1})},
      {title: words("Check the updated playlist", "核对歌单变化"), right: action("Spotify", "playlist.read", words("Blue Hour appears once.", "目标曲目出现一次。"))},
      {title: words("Post the requested follow-up", "发送确认留言"), right: action("Todoist", "comments.add", "Ready for doors", {comments: 1})},
      {title: words("Close the task after commenting", "留言后关闭待办"), right: action("Todoist", "tasks.close", words("Soundcheck is closed.", "试音待办已关闭。"), {closed: 1})}
    ],
    takeaway: words("Editing the playlist satisfied one part of the request. The comment and closed task leave separate records in Todoist.", "改好歌单只完成了一个步骤。确认留言和待办关闭各自会在 Todoist 中留下记录。")
  },
  cart: {
    name: words("Restore the original cart", "还原原购物车"),
    apps: ["Amazon"],
    rightName: words("Early StateGuard", "早期 StateGuard"),
    cue: words("An early workflow checks out the whole cart. Can it put a sold-out item back?", "早期流程将整车结账。库存已经卖空的商品还能放回去吗？"),
    query: words("Buy two sketchpads. Leave the fountain pen in my cart for later.", "买两本速写本，把钢笔留在购物车里。"),
    initial: {padsBought: 0, pensBought: 0, pensInCart: 1},
    checks: [
      {key: "padsBought", label: words("Sketchpads purchased", "买入速写本"), wanted: 2},
      {key: "pensBought", label: words("Pens purchased", "买入钢笔"), wanted: 0},
      {key: "pensInCart", label: words("Pens left in cart", "购物车中保留的钢笔"), wanted: 1}
    ],
    steps: [
      {title: words("Inspect the original cart", "查看原购物车"), both: action("Amazon", "cart.read", words("1 fountain pen in the cart. Only 1 left in stock.", "购物车中有一支钢笔，库存也只剩一支。"))},
      {title: words("Prepare the sketchpad order", "准备速写本订单"),
       left: action("Amazon", "cart.edit", words("Set the pen aside. Add 2 sketchpads.", "暂时移出钢笔，加入两本速写本。"), {pensInCart: 0}),
       right: action("Amazon", "cart.edit", words("Add 2 sketchpads to the cart with the pen.", "在已有钢笔的购物车中加入两本速写本。"))},
      {title: words("Check out the basket", "购物车结账"),
       left: action("Amazon", "orders.create", words("2 sketchpads purchased.", "买入两本速写本。"), {padsBought: 2}),
       right: action("Amazon", "orders.create", words("2 sketchpads and the last pen purchased.", "两本速写本和最后一支钢笔一起被买入。"), {padsBought: 2, pensBought: 1, pensInCart: 0})},
      {title: words("Restore the pen to the cart", "把钢笔放回购物车"),
       left: action("Amazon", "cart.add", words("Pen restored. Stock was available.", "仍有库存，钢笔已放回。"), {pensInCart: 1}),
       right: action("Amazon", "cart.add", words("Cannot add the pen. Stock is now zero.", "库存已为零，无法放回钢笔。"))}
    ],
    takeaway: words("ReAct meets the request in this example. Early StateGuard discovers the extra purchase after checkout, when it can no longer restore the cart.", "这个示例中 ReAct 完成了委托。早期 StateGuard 在结账后才发现多买了钢笔，此时已无法恢复购物车。")
  }
};
