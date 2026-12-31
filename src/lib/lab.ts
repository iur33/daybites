import { servingGrams } from "./servings";
import { cookedRiceNote, cookedRicePer100g } from "./food-references";
import {normalized as dishKey} from "./food-library";
import { fixedProducts } from "./dishes";
import { dayProgress } from "./day-progress";
import { withoutSoupSodium } from "./soup";
import { completeMeal } from "./meal-nutrients";
import {
  foodSchema,
  nextAmount,
  type Food,
  type LedgerView,
  type Meal,
  type Product,
} from "./journal";
import { lookupSingle } from "./food-lookup";
import { interpretShortcut } from "./shortcuts";

// Approximate portions for the lab. Calories and macros refer to the entire portion.
// Sodium (mg) and fibre (g) scaled to the portion, without additional seasoning.
// Health Canada, Nutrient Value of Some Common Foods, 2008 (rice, egg, fruit, milk, coffee, drumstick).
const portions: [
  string,
  Food["unit"],
  number,
  number,
  number,
  number,
  number,
  string,
  number?, number?,
][] = [
  ["鸡腿", "个", 1, 210, 0, 23, 13, "中等带皮熟鸡腿，可食部分约 100 g", 91, 0],
  ["鸡蛋", "个", 1, 72, 0.4, 6.3, 4.8, "约 50 g，不含煎油", 62, 0],
  ["米饭", "碗", 1, cookedRicePer100g.kcal * servingGrams.米饭 / 100, 42.3, 4.1, 0.5,
    `熟饭约 ${servingGrams.米饭} g。${cookedRiceNote}`, 2, 0.7],
  ["香蕉", "根", 1, 105, 27, 1.3, 0.4, "去皮约 120 g", 1, 2.1],
  ["苹果", "个", 1, 95, 25, 0.5, 0.3, "中等大小", 1, 3.4],
  ["牛奶", "mL", 250, 155, 12, 8, 8.5, "全脂纯牛奶", 103, 0],
  ["美式", "杯", 1, 5, 0, 0, 0, "无糖无奶", 5, 0],
  ["馒头", "个", 1, 220, 45, 7, 1, "约 100 g"],
];
const defaults: Product[] = portions.map(
  ([name, unit, amount, kcal, carbs, protein, fat, , sodiumMg, fiberG]) => ({
    id: name,
    name,
    aliases: name === "鸡蛋" ? ["水煮蛋", "煮鸡蛋"] : [],
    category: unit === "杯" || unit === "mL" ? "drink" : "food",
    basis: { unit, amount, nutrition: { kcal, carbs, protein, fat, sodiumMg, fiberG } },
    source: "estimate",
  }),
);
export const recorded = (view?: LedgerView) =>
  view?.entries.filter((e) => e.status === "recorded") ?? [];
export const total = (items: Food[]) =>
  Math.round(items.reduce((a, f) => a + (f.nutrition.kcal ?? 0), 0));
export const plain = (items: Food[]) => items.map((f) => foodSchema.parse(f));
// A previously logged label is a snapshot, not fresh consent to import it.
function historyFood(food: Food) {
  const value = foodSchema.parse(food);
  return value.source === "label" ? { ...value, fromLibrary: true } : value;
}
export async function fast(
  raw: string,
  meal: Meal,
  today: LedgerView,
  yesterday?: LedgerView,
) {
  const text = raw
    .normalize("NFKC")
    .replace(
      /^(补记)?(今天)?(早餐(?!店)|早饭|早上|午餐(?!肉)|午饭|晚餐|晚饭|加餐|中午|夜宵|下午茶|下午|晚上|上午|凌晨)?(?:([01]?\d|2[0-3])(?:点|时|:\d\d))?[ ,:]*/,
      "",
    )
    .replace(/[。!]$/, "")
    .trim();
  // A range is not a manual total equal to its upper endpoint.
  if (/\d\s*(?:到|至|[-~–—])\s*\d+(?:\.\d+)?\s*(?:大卡|千卡|kcal|克|g)/i.test(text)) return;
  const history = [...recorded(today), ...recorded(yesterday)].filter(e=>!today.dishes || e.source==="label" || e.official).sort((a, b) =>
    b.createdAt.localeCompare(a.createdAt),
  );
  if (/^(和昨天一样|跟昨天一样|照昨天|昨天同款)$/.test(text)) {
    const foods = recorded(yesterday).filter((e) => e.meal === meal).map(historyFood);
    return foods.length
      ? { foods, reply: "沿用昨天同一餐的份量" }
      : { foods, reply: "昨天这餐没有记录。吃了些什么？" };
  }
  if (/^(今天)?(吃了多少|总热量|多少大卡|热量汇总|吃了什么)[?]?$/.test(text)) {
    const all = recorded(today);
    return {
      foods: [],
      reply: all.length
        ? all
            .map((e) => e.name + " " + (e.nutrition.kcal ?? "未知") + " kcal")
            .join("、") +
          "。已知合计 " + dayProgress(all, today.goals).map(({label,amount,unit,missing}) =>
            label + (amount == null ? "未知" : amount + unit + (missing ? "（部分）" : ""))).join("、") + "。"
        : "今天还没有确认的记录。",
    };
  }
  // Explicit package counts use the saved size even when habits disable shortcuts.
  if (today.products?.length) {
    const hit = await lookupSingle(text, "record", today.products);
    if (hit?.kind === "save" && hit.status === "recorded") {
      const food = hit.changes[0].food;
      if (food.basis?.portion?.unit === food.unit && food.amount && food.nutrition.kcal != null) {
        const metric = portionToMetric(food);
        return { foods: [food], reply: "按个人食品库换算，" + food.name + " " + metric.amount + " " + metric.unit + "。" };
      }
    }
  }
  // Food-specific exceptions can change a fixed recipe or a label. Let the
  // contextual recognizer resolve them before any shortcut can reuse it.
  if(today.habits?.some(h=>{
    const scopes=["早餐","午餐","晚餐","加餐"];
    return !scopes.some(s=>h.includes(s)) || h.includes(scopes[["breakfast","lunch","dinner","snack"].indexOf(meal)]);
  }))return;
  const foods: Food[] = [],
    sources = new Set<string>();
  const parts = text.split(/[,、+和]|还有|以及/);
  for (const part of parts) {
    let name = part
      .trim()
      .replace(/^我?(?:又|刚刚|刚)?(?:吃|喝)了?/, "")
      .trim();
    if (!name) return;
    if (/^(?:没吃|不吃|不喝|没喝|没有|不要|去掉)/.test(name)) return;
    const scoops=dishKey(name).match(/^(?:(\d+(?:\.\d+)?)勺(.+)|(.+?)(\d+(?:\.\d+)?)勺)$/);
    if(scoops){
      const rule=today.measures?.find(m=>dishKey(m.name)===(scoops[2]??scoops[3]));
      if(rule){
        const grams=Math.round(Number(scoops[1]??scoops[4])*rule.grams/rule.scoops*10)/10;
        if(!grams || grams>50000)return;
        name=grams+"g"+rule.name;
      }
    }
    const label = await lookupSingle(name, "record", today.products ?? []);
    const saved=today.dishes?.find(d=>d.fixed && d.serving && dishKey(d.name)===dishKey(name))?.serving;
    const request=saved ? saved.amount+saved.unit+name : name;
    const own = label ?? await lookupSingle(request,"record",fixedProducts(today.dishes,today.products));

    if (own?.kind === "save" && own.changes[0].food.amount) {
      const item=own.changes[0].food;
      foods.push(label?item:{...item,note:"按固定做法的每 100 克参考值换算。"});
      sources.add(label?"个人食品库":"固定做法");
      continue;
    }
    // A later clause may supply the missing amount or override the recipe.
    if (own?.kind === "clarify" && parts.length > 1) return;
    const previous = history.find(
      (e) => e.name === name && e.amount && e.nutrition.kcal !== null,
    );
    if (previous) {
      foods.push(historyFood(previous));
      sources.add("最近记录");
      continue;
    }
    if (own?.kind === "clarify") return { foods: [], reply: own.question };
    const manual = name.match(
      /^(.{1,50}?)\s*(\d+(?:\.\d+)?)\s*(?:大卡|千卡|kcal)$/i,
    );
    if (manual && +manual[2] <= 100000) {
      foods.push({
        name: manual[1].trim(),
        amount: 1,
        unit: "份",
        category: "food",
        weight: "unknown",
        nutrition: { kcal: +manual[2], protein: null, carbs: null, fat: null },
        note: "按输入的总热量",
        explicitAmount: true,
        source: "manual",
      });
      sources.add("手填");
      continue;
    }
    const past: Product[] = Array.from(
      new Set(history.map((e) => e.name)),
    ).flatMap((key) => {
      const e = history.find(
        (x) => x.name === key && x.amount && x.nutrition.kcal !== null,
      );
      return e?.amount
        ? [
            {
              id: e.id,
              name: key,
              category: e.category,
              aliases: [],
              source: "estimate" as const,
              basis: { unit: e.unit, amount: e.amount, nutrition: e.nutrition },
            },
          ]
        : [];
    });
    const match = await lookupSingle(name, "record", past);
    if (match?.kind === "save") {
      const hit = match.changes[0].food;
      const e = history.find(
        (x) => x.name === hit.name && x.amount && x.nutrition.kcal !== null,
      );
      if (e && hit.amount && hit.unit === e.unit) {
        foods.push(nextAmount(historyFood(e), hit.amount));
        sources.add("最近记录");
        continue;
      }
    }

    const usual = defaults.find(p => p.name === name && p.basis.unit === "mL");
    const ref = await lookupSingle(
      usual ? usual.basis.amount + usual.basis.unit + name : name,
      "record",
      defaults,
    );
    if (ref?.kind === "save") {
      const f = ref.changes[0].food;
      foods.push({
        ...f,
        fromLibrary: false,
        note:
          "每" +
          (f.unit === "mL" && f.basis ? f.basis.amount + " mL" : f.unit) +
          " · " +
          portions.find((p) => p[0] === f.name)?.[7],
        research: undefined,
      });
      sources.add("常见份量估算");
      continue;
    }
    const shortcut = interpretShortcut(name, [], today.day, "record");
    if (shortcut?.kind !== "save" || shortcut.changes.some((c) => c.entryId))
      return;
    foods.push(shortcut.changes[0].food);
    sources.add("常见份量估算");
  }
  return { foods, reply: [...sources].join(" · ") };
}

export function resize(text: string, foods: Food[]) {
  const match =
    /^(.*?)(?:只吃了|只吃|吃了|改成|改为|剩了)?一?半(?:份)?[。！]?$/.exec(text);
  if (
    !match ||
    !foods.length ||
    !foods.some((f) => !match[1] || f.name === match[1])
  )
    return;
  return foods.map((f) =>
    f.amount && (!match[1] || f.name === match[1])
      ? nextAmount(f, f.amount / 2)
      : f,
  );
}

export function beijingHour() {
  return Number(
    new Date().toLocaleString("en-GB", {
      hour: "2-digit",
      hourCycle: "h23",
      timeZone: "Asia/Shanghai",
    }),
  );
}
// A correction must be a complete statement, not a question or a new dish.
export function draftMealCorrection(text: string): Meal | undefined {
  const match = text.trim().match(/^(?:刚刚|刚才|上一笔|上一餐|这笔|这餐|这顿|这个|这|其实|应该|今天|是|的|改成|改为|记为|记到|记入|算作|算是|算|补记|\s)*(早餐|早饭|午饭|午餐|晚餐|晚饭|加餐|夜宵|宵夜)(?:吧|了)?[。！!]*$/);
  return match ? statedMeal(match[1]) : undefined;
}
export function statedMeal(text: string): Meal | undefined {
  // A single explicit trailing assignment overrides time-of-day inference.
  const suffix = text.match(/(?:算是|算作|记为|记作|记到|记入|计入|当[作做]?|归到|归入|作为)(?:今天的?|昨天的?)?(早餐|午餐|晚餐|加餐|早饭|午饭|晚饭|夜宵|宵夜)(?:吧|了)?[。！!\s]*$/);
  if (suffix && !/(?:不|别|没|不要|不能|不想|可以|能否|是不是|算不)(?:[把拿将用][^，,；;。]{1,16})?$/.test(text.slice(0,suffix.index).trimEnd())
    && !/(早餐|午餐(?!肉)|晚餐|加餐|夜宵|宵夜|早饭|午饭|晚饭)/.test(text.slice(0,suffix.index))) {
    return statedMeal(suffix[1]);
  }
  const s = text.replace(
    /^(?:今天|补记|我|这是|这顿是|改成|改为|算作|记为|记到|记入|计入|其实是|是|的|\s)+/,
    "",
  );
  if (/^(早餐(?!店)|早饭|早点|早上|清晨)/.test(s)) return "breakfast";
  if (/^(午餐(?!肉)|午饭|中午)/.test(s)) return "lunch";
  if (/^(晚餐|晚饭|傍晚)/.test(s)) return "dinner";
  if (/^(加餐|夜宵|宵夜|下午茶|零食)/.test(s)) return "snack";
}
export function inferMeal(
  text: string,
  foods: Food[],
  now = beijingHour(),
): Meal {
  const explicit = statedMeal(text);
  if (explicit) return explicit;
  const time = text
    .normalize("NFKC")
    .match(
      /(?:^|今天|上午|下午|晚上|凌晨|补记|\s)([01]?\d|2[0-3])(?:点|时|:\d\d)/,
    );
  let hour = time ? Number(time[1]) : now;
  if (time && /下午|晚上/.test(time[0]) && hour < 12) hour += 12;
  if (!time && /^(今天)?下午/.test(text)) hour = 15;
  if (!time && /^(今天)?上午/.test(text)) hour = 9;
  if (!time && /^(今天)?晚上/.test(text)) hour = 19;
  if (hour < 5 || hour >= 22) return "snack";
  const light =
    foods.length > 0 &&
    foods.every(
      (f) =>
        f.category === "drink" ||
        f.category === "snack" ||
        /苹果|香蕉|水果|饼干|坚果|薯片|蛋糕|冰淇淋|奶茶|咖啡|美式|酸奶/.test(
          f.name,
        ),
    );
  if (light && !(hour < 10 && foods.some((f) => /牛奶|豆浆|酸奶/.test(f.name))))
    return "snack";
  const main =
    foods.some((f) =>
      /饭|面条|拉面|麻辣烫|汉堡|水饺|米粉|套餐|鸡腿|盖浇|火锅/.test(f.name),
    ) || total(foods) >= 350;
  if (hour < 10) return "breakfast";
  if (hour === 10) return main ? "lunch" : "breakfast";
  if (hour < 14) return "lunch";
  if (hour < 17) return main ? (hour < 16 ? "lunch" : "dinner") : "snack";
  if (hour < 21 || main) return "dinner";
  return "snack";
}

// Numeric references are applied locally, independently of model estimates.
export async function reconcile(
  items: Food[],
  products: Product[],
  draft: Food[],
) {
  let matched = false;
  const foods = await Promise.all(
    items.map(async (item) => {
      if(item.differentRecipe || item.official || item.source === "label" || item.source === "manual" || item.catalog)return item;
      const old = draft.filter(
        (f) => f.name === item.name && f.unit === item.unit,
      );
      if (
        old.length === 1 &&
        !(old[0].partialSoup && item.partialSoup === false) &&
        old[0].amount &&
        item.amount &&
        (old[0].catalog || old[0].fromLibrary || old[0].official || old[0].source === "manual" || old[0].source === "label")
      ) {
        matched = true;
        return completeMeal(nextAmount(old[0], item.amount), item);
      }
      if (!products.length || !item.amount || item.official) return item;
      const hit = await lookupSingle(
        item.amount + item.unit + item.name,
        "record",
        products,
      );
      if (hit?.kind !== "save" || hit.changes[0].food.nutrition.kcal === null)
        return item;
      matched = true;
      const ref=hit.changes[0].food;
      if(products.some(p=>p.id.startsWith("dish:")&&p.name===ref.name))ref.note="按固定做法的每 100 克参考值换算。";
      return completeMeal(ref, item);
    }),
  );
  return {
    foods: foods.map((food, i) => {
      const partial = items[i].partialSoup ?? food.partialSoup;
      return partial ? withoutSoupSodium(food) : food;
    }),
    matched,
  };
}

export function metricFood(input: Food): Food {
  const food = portionToMetric(input);
  if (!food.amount || food.unit === "g" || food.unit === "mL") return food;
  if (
    food.category === "drink" &&
    food.source === "estimate" &&
    !food.fromLibrary
  ) {
    const size =
      food.unit === "瓶"
        ? 500
        : food.unit === "杯"
          ? /大杯/.test(food.name)
            ? 450
            : /小杯/.test(food.name)
              ? 200
              : 250
          : 0;
    const volume = size * food.amount;
    if (volume > 0 && volume <= 50000)
      return {
        ...food,
        unit: "mL",
        amount: volume,
        basis: {
          amount: volume,
          unit: "mL",
          nutrition: food.nutrition,
          portion: { unit: food.unit, size, estimated: true },
        },
        note: ("每" + food.unit + "约 " + size + " mL。" + food.note).slice(0, 300),
      };
  }
  return food;
}

function portionToMetric(food: Food): Food {
  const { basis, unit, amount } = food;
  if (!amount || unit === "g" || unit === "mL") return food;
  if (
    basis?.portion?.unit === unit &&
    (basis.unit === "g" || basis.unit === "mL")
  ) {
    const size = amount * basis.portion.size;
    return size <= 50000
      ? { ...food, amount: Math.round(size * 1000) / 1000, unit: basis.unit }
      : food;
  }
  if (food.source !== "estimate" || food.fromLibrary) return food;
  const ref = portions.find((p) => p[0] === food.name && p[1] === unit);
  const defaultSize =
    ref && food.note.startsWith("每" + unit + " · ") ? servingGrams[food.name] : null;
  const explicit = food.note.match(
    /^约?\s*(\d+(?:\.\d+)?)\s*(克|g|毫升|ml)(?![a-z])/i,
  );
  const size = defaultSize ?? (explicit ? Number(explicit[1]) / amount : 0);
  const value = Math.round(size * amount * 1000) / 1000;
  if (!size || !value || value > 50000) return food;
  const metric = defaultSize
    ? food.category === "drink"
      ? "mL"
      : "g"
    : /ml|毫升/i.test(explicit![2])
      ? "mL"
      : "g";
  return {
    ...food,
    amount: value,
    unit: metric,
    note: defaultSize ? food.note : "原估计 " + food.note,
    basis: {
      amount: value,
      unit: metric,
      nutrition: food.nutrition,
      portion: { unit, size, estimated: true },
    },
  };
}
