using System;
using System.Collections;
using System.Web.Script.Serialization;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace OpenComputerUseDesktop
{
    // Presentation derives exclusively from the same raw action and authorized
    // viewport passed to the backend. Model-generated guide metadata is untrusted.
    internal sealed class GuideCandidate
    {
        internal string Kind;
        internal int[] Viewport;
        internal int[] Target;
        internal int[] Start;
        internal int[] End;
        internal int[] ElementPoint;
        internal string SummaryKey;
        internal object SummaryArg;

        internal static int[] Ints(object value, int count)
        {
            var list = value as IList;
            if (list == null || list.Count != count) return null;
            var result = new int[count];
            for (int i = 0; i < count; i++)
            {
                if (!(list[i] is int)) return null;
                result[i] = (int)list[i];
            }
            return result;
        }

        internal static bool ValidRect(int[] r)
        { return r != null && r.Length == 4 && r[2] > r[0] && r[3] > r[1]; }

        internal static bool Contains(int[] outer, int[] inner)
        {
            return ValidRect(outer) && ValidRect(inner) && inner[0] >= outer[0] &&
                inner[1] >= outer[1] && inner[2] <= outer[2] && inner[3] <= outer[3];
        }

        internal static bool ContainsPoint(int[] bounds, int[] point)
        {
            return ValidRect(bounds) && point != null && point.Length == 2 &&
                point[0] >= bounds[0] && point[0] < bounds[2] &&
                point[1] >= bounds[1] && point[1] < bounds[3];
        }

        internal static int[] Center(int[] r)
        {
            return !ValidRect(r) ? null : new[] {
                (int)(r[0] + ((long)r[2] - r[0]) / 2),
                (int)(r[1] + ((long)r[3] - r[1]) / 2) };
        }

        internal static int[] Intersect(int[] a, int[] b)
        {
            if (!ValidRect(a) || !ValidRect(b)) return null;
            var intersection = new[] { Math.Max(a[0],b[0]), Math.Max(a[1],b[1]),
                Math.Min(a[2],b[2]), Math.Min(a[3],b[3]) };
            return ValidRect(intersection) ? intersection : null;
        }

        // A real point candidate selects its monitor by the exact verified
        // hotspot, not by the target window's largest monitor intersection.
        internal int[] MonitorAnchor()
        {
            if (Kind == "element" || Kind == "invoke") return ElementPoint;
            if (Kind == "click" || Kind == "drag") return Start;
            return null;
        }

        internal static int[] Point(int[] r, int x, int y)
        {
            // Match desktop.py:_normalized_point, including both edge pixels.
            return new int[] {
                (int)(r[0] + (((long)r[2] - r[0] - 1) * x + 500) / 1000),
                (int)(r[1] + (((long)r[3] - r[1] - 1) * y + 500) / 1000)
            };
        }

        // Render only fixed navigation/key names and at most one ASCII key,
        // never arbitrary model text. This is a display allowlist, not an
        // action authorization; the backend retains its own shortcut policy.
        private static string SafeKey(string raw)
        {
            var names = raw.Trim().ToLowerInvariant().Split('+');
            if (names.Length < 1 || names.Length > 3) return null;
            for (int i = 0; i < names.Length; i++)
            {
                string n = names[i].Trim().Replace(" ", "_");
                if (n == "control" || n == "control_l" || n == "control_r" || n == "ctrl_l" || n == "ctrl_r") n = "ctrl";
                if (n == "shift_l" || n == "shift_r") n = "shift";
                if (n == "return") n = "enter";
                if (n == "esc") n = "escape";
                if (n == "pageup" || n == "prior") n = "page_up";
                if (n == "pagedown" || n == "next") n = "page_down";
                if (n.StartsWith("kp_", StringComparison.Ordinal)) n = "numpad_" + n.Substring(3);
                names[i] = n;
                if (i != names.Length - 1 && n != "ctrl" && n != "shift") return null;
            }
            string key = names[names.Length - 1];
            string[] known = { "tab", "enter", "escape", "backspace", "space", "page_up", "page_down", "end", "home",
                "left", "up", "right", "down", "delete", "comma", "period", "slash", "minus", "equal", "less", "greater",
                "question", "underscore", "plus", "numpad_multiply", "numpad_add", "numpad_subtract", "numpad_decimal", "numpad_divide", "numpad_enter" };
            if (Array.IndexOf(known, key) < 0 && !(key.Length == 1 && key[0] >= 'a' && key[0] <= 'z') &&
                !(key.Length == 8 && key.StartsWith("numpad_", StringComparison.Ordinal) && key[7] >= '0' && key[7] <= '9')) return null;
            return String.Join("+", names);
        }

        internal static bool SemanticFeedbackVerified(Json result)
        {
            object state, delivered, unknown, fresh, uncertain, complete, changed, rawEvidence, afterView;
            if (result == null || !result.TryGetValue("state", out state) || !Equals(state, "observed") ||
                !result.TryGetValue("delivered", out delivered) || !Equals(delivered, true) ||
                !result.TryGetValue("unknown", out unknown) || !Equals(unknown, false) ||
                !result.TryGetValue("fresh", out fresh) || !Equals(fresh, true) ||
                !result.TryGetValue("uncertain", out uncertain) || !Equals(uncertain, false) ||
                !result.TryGetValue("accessibility_complete", out complete) || !Equals(complete, true) ||
                !result.TryGetValue("changed", out changed) || !(changed is bool) ||
                !result.TryGetValue("after_view", out afterView) || !(afterView is Json) ||
                !result.TryGetValue("evidence", out rawEvidence)) return false;
            var evidence = rawEvidence as Json;
            object evUncertain, evChanged, titleChanged, focusChanged, added, removed, summary, titleBefore, titleAfter;
            if (evidence == null || !evidence.TryGetValue("uncertain", out evUncertain) || !Equals(evUncertain, false) ||
                !evidence.TryGetValue("changed", out evChanged) || !Equals(evChanged, changed) ||
                !evidence.TryGetValue("title_changed", out titleChanged) || !(titleChanged is bool) ||
                !evidence.TryGetValue("focus_changed", out focusChanged) || !(focusChanged is bool) ||
                !evidence.TryGetValue("controls_added", out added) || !(added is IList) ||
                !evidence.TryGetValue("controls_removed", out removed) || !(removed is IList) ||
                !evidence.TryGetValue("summary", out summary) || !(summary is string) ||
                !evidence.TryGetValue("title_before", out titleBefore) || !(titleBefore is string) ||
                !evidence.TryGetValue("title_after", out titleAfter) || !(titleAfter is string)) return false;
            foreach (object item in (IList)added) if (!(item is string)) return false;
            foreach (object item in (IList)removed) if (!(item is string)) return false;
            // A repaint can be unrelated to the delivered button action.
            return (bool)titleChanged || (bool)focusChanged ||
                ((IList)added).Count != 0 || ((IList)removed).Count != 0;
        }

        internal static GuideCandidate Derive(Json view, string raw)
        {
            try
            {
                if (view == null || !view.ContainsKey("rect") || !CandidateUnicode.ValidRaw(raw)) return null;
                int[] rect = Ints(view["rect"], 4);
                if (!ValidRect(rect)) return null;
                var parsed = new JavaScriptSerializer().Deserialize<Json>(raw);
                if (parsed == null || parsed.Count != 1) return null;
                var result = new GuideCandidate { Viewport = rect, Target = rect };
                if (parsed.ContainsKey("element_ref") || parsed.ContainsKey("invoke_element_ref"))
                {
                    bool semantic = parsed.ContainsKey("invoke_element_ref");
                    string reference = parsed[semantic ? "invoke_element_ref" : "element_ref"] as string;
                    if (String.IsNullOrEmpty(reference) || !view.ContainsKey("controls")) return null;
                    var list = view["controls"] as IList;
                    if (list == null) return null;
                    int matches = 0;
                    foreach (object item in list)
                    {
                        var element = item as Json;
                        if (element == null || !element.ContainsKey("element_ref") ||
                            !String.Equals(element["element_ref"] as string, reference, StringComparison.Ordinal)) continue;
                        if (++matches != 1 || !element.ContainsKey("rect")) return null;
                        if (semantic && (!element.ContainsKey("role") || !Equals(element["role"], "Button"))) return null;
                        result.Target = Ints(element["rect"], 4);
                    }
                    if (matches != 1 || !ValidRect(result.Target)) return null;
                    // The backend clicks the exact original UIA center and
                    // requires that point inside the captured client viewport.
                    // A partially clipped rect is allowed only when its center
                    // remains inside; never move the hotspot by clipping.
                    result.ElementPoint = Center(result.Target);
                    if (!ContainsPoint(rect, result.ElementPoint)) return null;
                    result.Target = Intersect(rect, result.Target);
                    if (result.Target == null) return null;
                    result.Kind = semantic ? "invoke" : "element";
                    result.SummaryKey = semantic ? "guide_action_invoke" : "guide_action_element";
                }
                else if (parsed.ContainsKey("click") || parsed.ContainsKey("drag"))
                {
                    bool drag = parsed.ContainsKey("drag");
                    // Pixel observations alone authorize coordinate actions.
                    if (!view.ContainsKey("jpeg") && !view.ContainsKey("zoom_jpeg")) return null;
                    var xy = Ints(parsed[drag ? "drag" : "click"], drag ? 4 : 2);
                    if (xy == null || Array.Exists(xy, n => n < 0 || n > 1000)) return null;
                    result.Start = Point(rect, xy[0], xy[1]);
                    result.End = drag ? Point(rect, xy[2], xy[3]) : result.Start;
                    result.Target = new int[] { Math.Min(result.Start[0], result.End[0]), Math.Min(result.Start[1], result.End[1]),
                        Math.Max(result.Start[0], result.End[0]) + 1, Math.Max(result.Start[1], result.End[1]) + 1 };
                    result.Kind = drag ? "drag" : "click";
                    result.SummaryKey = drag ? "guide_action_drag" : "guide_action_click";
                }
                else if (parsed.ContainsKey("type"))
                {
                    var value = parsed["type"] as string;
                    int count = CandidateUnicode.CountScalars(value, 400);
                    if (count <= 0 || value.IndexOf('\0') >= 0) return null;
                    result.Kind = "type";
                    result.SummaryKey = "guide_action_type";
                    result.SummaryArg = count;
                    // Never echo typed content in the capsule, subtitle or overlay.
                }
                else if (parsed.ContainsKey("key"))
                {
                    var value = parsed["key"] as string;
                    if (String.IsNullOrWhiteSpace(value) || CandidateUnicode.CountScalars(value.Trim(), 40) <= 0) return null;
                    result.Kind = "key";
                    result.SummaryArg = SafeKey(value);
                    result.SummaryKey = result.SummaryArg == null ? "guide_action_key" : "guide_action_key_named";
                    // Do not echo arbitrary model-provided key strings.
                }
                else if (parsed.ContainsKey("scroll"))
                {
                    if (!(parsed["scroll"] is int)) return null;
                    int amount = (int)parsed["scroll"];
                    if (amount == 0 || amount < -20 || amount > 20) return null;
                    result.Kind = "scroll";
                    result.SummaryKey = amount > 0 ? "guide_action_scroll_up" : "guide_action_scroll_down";
                    result.SummaryArg = Math.Abs(amount);
                }
                else return null;
                return result;
            }
            catch (Exception) { return null; }
        }
    }
}
