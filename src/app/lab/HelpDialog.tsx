"use client";

import { useRef, useState } from "react";
import { BookOpen, ShieldCheck, X } from "lucide-react";
import Image from "next/image";
import { providerLabel, voiceLabels, type SiteServices } from "@/lib/site-model";
import "./help.css";

function Guide() {
  const [zoom, setZoom] = useState(false);
  const [failed, setFailed] = useState(false);
  return <>
    <ol className="quick-guide">
      <li><b>发照片记餐</b><p>点加号选图，也可粘贴或拖入，最多三张。发送前只在本机预览，点缩略图可裁剪。可先写说明，点发送后才上传并一起识别。单独发图会新建草稿，点「补充上一餐」可选择已有草稿或已记餐次。确认后才入账。</p></li>
      <li><b>语音补充</b><p>站点启用语音转写后，点输入框右侧的麦克风，说完点勾转成文字，点叉取消。可连续录音或搭配照片，核对文字后再发送。</p></li>
      <li><b>修改草稿</b><p>点上方草稿标题收起或展开。用 − 和 ＋ 每次调整 10 克或 10 毫升，按份计的食物每次调整一个单位。也可直接输入或发消息说想改什么。点菜名编辑，点行尾箭头查看依据、复制或移除。点「撤销」退一步，点「重置」恢复最初的草稿。</p></li>
      <li><b>查热量 · 手动记</b><p>不用模型也能查食物和做法。先选部位、生熟和是否吃皮，再填食物总重和需要扣除的骨头或剩余。油和调料只填额外吃下的量。热量为参考值，未提供的营养记为未知。</p></li>
      <li><b>用外卖订单记餐</b><p>只发订单先保留菜品。再说「计入今天的早餐」，核对后确认。送达时间不决定餐次。</p></li>
      <li><b>下次直接报菜名</b><p>展开菜品详情，点「仅记这餐」，改选「记住菜名」或「固定做法」，确认这餐即可。在「食品库 → 菜名词表」修改做法、每百克营养、默认数量和每份克重。</p></li>
    </ol>
    <div className="meal-guide">
      <h3>推荐记录方式</h3>
      <p>写清餐次、食物和分量，没称重就说几碗、几块。</p>
      <blockquote>午餐吃了半碗米饭、一个鸡腿，鸡皮没吃。</blockquote>
      <p>餐前餐后尽量从同一角度拍，一起发。</p>
      <div className="meal-guide-photo">
        <button type="button" aria-label={zoom ? "缩小餐前餐后对比图" : "放大餐前餐后对比图"}
          aria-pressed={zoom} onClick={() => setZoom(!zoom)}>
          <Image src="/guides/meal-example.png" width={1536} height={1024}
            sizes={zoom ? "820px" : "(max-width: 460px) 92vw, 408px"}
            unoptimized={failed} onError={() => setFailed(true)}
            alt="图一餐前，图二餐后。米饭吃了约120克，白切鸡和香煎鸡排都没吃皮，豆芽和包菜剩了一点。" />
        </button>
      </div>
    </div>
  </>;
}

function Privacy({ services }: { services: SiteServices }) {
  const { modelProvider: provider } = services;
  const voice = voiceLabels(services);
  const transcriber = services.voiceProviders ? voice[0] : voice.join(" 或 ");
  return <>
    <p className="guide-hint">食迹 DayBites · 自建版</p>
    <h3>账号与登录</h3>
    <p>本站使用登录码或邀请码验证身份，与食迹官方站的账号和账本相互独立。登录后，浏览器通过 Cookie 保持登录，最长 30 天。拿到登录码或邀请码的人可以登录同一账户，请勿公开分享。</p>
    <h3>记餐和食品库</h3>
    <p>为了跨设备查看，服务器按账号保存饮食记录、日期、营养数据、估算说明、估算温度、目标、食品库、待确认的入库建议。记录中可能包含你提供的饮食信息。</p>
    <h3>图片、对话与第三方处理</h3>
    <p>{provider ? `本站当前使用 ${providerLabel(provider)} 处理智能识别。` :
      provider === null ? "本站当前未启用模型识别。" : "本站管理员选择识别服务。"}
      管理员可以切换服务商。本站成员共用站点配置，密钥由部署者提供或加密保存在本站服务器。</p>
    {voice.length > 0 && <p>语音输入由你主动开启。点完成或录满 60 秒后，本站会将录音交给 {transcriber} 转写。{services.voiceProviders && voice[1] && `首选服务当月额度用完后改由 ${voice[1]} 转写。`}本站不保存录音，也不将音频用于共享样本。录音时取消不会上传，转写中取消只能停止等待。转写文字可编辑，点发送后按普通文字处理，适用相同的共享设置。</p>}
    <p>常见食物优先在本地匹配。需要智能识别时，食迹会将本次文字和压缩照片、当前草稿、同一账号设备当地当天的对话、食物识别文字明细、所选日账本明细与目标交由本站配置的模型服务商处理。还会提供当日营养合计、缺失项和你确认的饮食习惯和个人菜名词表。每次智能对话还会发送本账号完整菜名词表、固定做法的每百克参考值和营养库品名与别名。确认餐次时只收录你选中的新菜名。对话中核对过的营养表、官网标准份和食品勺重换算经你同意才会存入营养库。智能识别会参考已保存的食品换算。候选习惯经你确认才会保存，可在「食品库 → 习惯表」修改或删除。根据对话需要，模型可查询本人食品库和过去 365 天内的账本。图片或复杂餐次可能由同一模型再次复核，复核可能再次处理本次照片。一次智能识别按一次额度统计，工具调用和复核产生的模型用量都计入 Token。</p>
    <p>主页选图、粘贴、拖入和裁剪照片仅在设备本地进行。点发送或按回车发送时才上传所选压缩照片及本次说明，可能消耗识别额度。后续对话使用解析文字。点照片下的「引用原图追问」，输入问题后，可选「仅发送文字」或「复查原图并发送」。后者仅授权模型复查这组照片一次。服务器按账号临时保存当天消息、回复、识别文字和压缩照片。点聊天中的照片可看大图，刷新或在其他设备登录同一账号也能查看。聊天照片与可选的记餐样本共享分开保存。跨天不再带入，消息和聊天照片满 24 小时后在下次读写时清除。对话过长时会优先保留当前任务、你引用的轮次和近期对话。刷新后未确认的草稿和修改不会自动入账。食品库智能填入在选图后或文字输入停顿后可能自动提交。请先裁掉人脸、地址、订单号等无关信息。</p>
    <p>对话临时存储与账本和自愿共享样本分开。第三方服务如何处理及保留请求取决于其自身政策。</p>
    <h3>自愿共享记餐样本（默认关闭）</h3>
    <p>在「我的 → 记餐样本共享」单独同意后，从新建的主页记餐草稿开始收集，供本站维护者用于食物识别、份量和营养估算的评测及后续模型训练。拒绝不影响记餐。不追溯历史，不收集咨询、反馈或食品库上传作为样本。</p>
    <p>服务器可临时在内存中保留本次图片，最长 30 分钟。确认入账后，图片按食物分组并去除定位等元数据。同意共享原话后，图文和纯文字样本都会保留经敏感信息筛查的首次记餐原文、后续生效的修正原文和手动调整说明，并按最终入账内容生成合并描述和标签。修正后仍会保留最初描述和修正过程，删除整个样本对应的餐食或关闭共享可清除。旧版授权不会自动扩展。两类样本均包含随机代号、日期、餐次、菜名、份量、营养值和估算说明。不会附带账号名称、邀请码或整段聊天。</p>
    <p>样本存于服务器独立的受限目录，仅供授权维护人员使用。自动筛查可能遗漏照片或文字中的身份信息，请避免提交敏感内容。样本随账本更正、删除，未删除时持续保留。随时在原处关闭并删除该账户的样本及图片，账本不受影响。</p>
    <h3>意见反馈</h3>
    <p>点主页「反馈今日对话」会直接把当前页面今日全部问答、照片解析文字和当时的餐食明细随账号提交给维护人员。不附原图，也不含输入框里未发送的内容。反馈单独保存，不随当天对话过期，不交给识别模型，不扣额度。</p>
    <p>只想反馈某个问题，可在「我的 → 意见反馈」或发送「我要反馈」手动填写。手动反馈只提交你填写的文字和选择的图片，请先遮挡个人信息。</p>
    <h3>谁能看到数据</h3>
    <p>普通账号只能查看自己的数据。为管理额度和成本，服务器记录每日请求次数和累计 Token。管理员可查看各账号名称、请求数和 Token。具备服务器权限的维护人员在维护和备份时可接触账本数据。</p>
    <h3>保存、更正与删除</h3>
    <p>当前未设置自动清除期限。退出登录会清除本机登录凭证，服务器记录仍保留。你可以修改每日目标、从食品库移除食品，或在主页展开今日目标修改或删除餐食。移除食品不会删除历史餐食。</p>
    <p>如需更正、删除记录或停用账号，请联系本站管理员，说明账号名称和处理范围，无需提供邀请码。历史备份可能仍保留先前的数据。</p>
  </>;
}

export function HelpDialog({ privacy = false, services = {} }: { privacy?: boolean; services?: SiteServices }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [open, setOpen] = useState(false);
  const title = privacy ? "隐私协议" : "食迹使用教程";
  return <>
    <button type="button" className="help-trigger" aria-haspopup="dialog"
      onClick={() => { dialog.current?.showModal(); setOpen(true); }}>
      {privacy ? <ShieldCheck size={16} /> : <BookOpen size={17} />}
      {privacy ? title : "教程"}
    </button>
    <dialog className="help-dialog" aria-label={title} ref={dialog}
      onClose={() => setOpen(false)}
      onClick={e => { if (e.target === e.currentTarget) dialog.current?.close(); }}>
      <div className="help-heading">
        <h2>{title}</h2>
        <button type="button" aria-label="关闭" onClick={() => dialog.current?.close()}><X size={21} /></button>
      </div>
      {open && <div className="help-content">{privacy ? <Privacy services={services} /> : <Guide />}</div>}
    </dialog>
  </>;
}
