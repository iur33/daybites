import { useRef, useState } from "react";
import { Search } from "lucide-react";
import { Sheet } from "@/components/ui";
import { fixedProducts } from "@/lib/dishes";
import { asManual, blankFood, changeUnit, replaceServing, resizeFood, validServing } from "@/lib/draft-food";
import { categoryLabels, categorySchema, foodSchema, meals, trackedFields, unitSchema,
  weightLabels, weightSchema, type Food, type LedgerView, type Meal } from "@/lib/journal";
import { foodBasis } from "@/lib/meal-assist";
import { FoodPicker } from "./FoodPicker";

type Props = {
  initial?: Food;
  lookup: boolean;
  meal: Meal;
  view: LedgerView;
  close: () => void;
  apply: (food: Food) => void;
};

// Changes stay inside this dialog until the user applies the whole row. Searching
// and switching candidates cannot mutate the active proposal.
export function FoodEditor({ initial, lookup, meal, view, close, apply }: Props) {
  const [food, setFood] = useState(initial ?? blankFood());
  const [search, setSearch] = useState(lookup || !initial);
  const [error, setError] = useState("");
  const [amount, showAmount] = useState(String(food.amount ?? ""));
  const amountStart = useRef<Food | undefined>(undefined);
  const [warning, setWarning] = useState("");
  const products = view.products ?? [];

  function replace(next: Food) {
    showAmount(String(next.amount ?? ""));
    setFood(replaceServing(food, next));
    setError("");
    setWarning("");
    setSearch(false);
  }

  function submit() {
    if (!food.name.trim()) { setError("请填写食物名称。"); return; }
    if (!amount || !food.amount) { setError("请补充实际吃下的份量。"); return; }
    if (!validServing(food)) { setError("营养数据超出范围，请核对份量。"); return; }
    const value = foodSchema.safeParse(food);
    if (!value.success) { setError("请核对名称、份量和营养数据。"); return; }
    apply(value.data);
  }

  return <Sheet title={search ? "查食物和做法" : initial ? "编辑食物" : "添加食物"}
    busy={false} close={close} error={error}>
    {search ? <FoodPicker food={food} products={[...products, ...fixedProducts(view.dishes, products)]}
      choose={replace} manual={name => {
        if (!food.name) setFood({ ...food, name });
        setSearch(false);
      }} /> :
      <form className="food-form" onSubmit={e => { e.preventDefault(); submit(); }}>
        <label>食物名称
          <input autoComplete="off" required maxLength={100} value={food.name}
            onChange={e => {
              setFood({ ...(food.amount ? asManual(food) : food), name: e.target.value });
              if (food.amount) setWarning("改名会保留当前营养。更换食物或做法时，请重新查库或手动改数值。");
            }} />
        </label>
        <button type="button" className="food-secondary" onClick={() => { setError(""); setSearch(true); }}>
          <Search size={16} /> 查食物和做法
        </button>
        <div className="food-grid two">
          <label>份量
            <input type="number" inputMode="decimal" min="0.001" max="50000" step="any" required
              value={amount} onFocus={() => { amountStart.current = food; }}
              onBlur={() => { amountStart.current = undefined; }} onChange={e => {
                showAmount(e.target.value);
                if (e.target.validity.valid) setFood(resizeFood(amountStart.current ?? food, e.target.valueAsNumber));
              }} />
          </label>
          <label>单位
            <select value={food.unit} onChange={e => {
              const next = changeUnit(food, e.target.value as Food["unit"]);
              replace(next);
              if (!next.amount) setWarning("新单位没有换算依据，请按实际份量重新填写营养。");
            }}>
              {unitSchema.options.map(u => <option key={u} value={u}>{u === "g" ? "克 (g)" : u}</option>)}
            </select>
          </label>
          <label>餐次
            <select value={food.mealHint ?? meal} onChange={e => setFood({ ...food, mealHint: e.target.value as Meal })}>
              {meals.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
            </select>
          </label>
          <label>类别
            <select value={food.category} onChange={e => setFood({ ...food, category: e.target.value as Food["category"] })}>
              {categorySchema.options.map(c => <option key={c} value={c}>{categoryLabels[c]}</option>)}
            </select>
          </label>
          {food.unit === "g" && <label>称重方式
            <select value={food.weight} onChange={e => {
              const weight = e.target.value as Food["weight"];
              setFood({ ...asManual(food), weight });
              setWarning(weight === "bone_in" ? "查库时请扣除骨头，手填营养只计实际吃下的部分。" :
                "请重新核对生熟重对应的营养，原数值仍可编辑。");
            }}>
              {weightSchema.options.map(w => <option key={w} value={w}>{weightLabels[w] || "未注明"}</option>)}
            </select>
          </label>}
        </div>
        {warning && <p role="status">{warning}</p>}
        <h3>整份营养 <small>{foodBasis(food)}</small></h3>
        <p>留空表示未知。改动数值后按手动填写计算。</p>
        <div className="food-grid">
          {trackedFields.map(({ key, label, unit }) => <label key={key}>{label} ({unit})
            <input type="number" inputMode="decimal" placeholder="—" step="any" min="0" max="100000"
              value={food.nutrition[key] ?? ""}
              onChange={e => setFood({ ...asManual(food),
                nutrition: { ...food.nutrition, [key]: e.target.value === "" ? null : e.target.valueAsNumber } })} />
          </label>)}
        </div>
        <label>做法与备注
          <textarea rows={3} maxLength={300} value={food.note} placeholder="例如，鸡腿去皮，酱料只吃了一半"
            onChange={e => setFood({ ...food, noteEdited: true, note: e.target.value })} />
        </label>
        <button type="submit" className="primary food-apply">{initial ? "更新草稿" : "添加到草稿"}</button>
      </form>}
  </Sheet>;
}
