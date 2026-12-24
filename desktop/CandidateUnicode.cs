using System;

namespace OpenComputerUseDesktop
{
    // Match the backend's Unicode code-point limits without allowing a JSON
    // serializer to silently replace an invalid isolated surrogate.
    internal static class CandidateUnicode
    {
        internal static int CountScalars(string value, int limit)
        {
            if (value == null) return -1;
            int count = 0;
            for (int i = 0; i < value.Length; i++)
            {
                if (Char.IsHighSurrogate(value[i]))
                {
                    if (i + 1 == value.Length || !Char.IsLowSurrogate(value[++i])) return -1;
                }
                else if (Char.IsLowSurrogate(value[i])) return -1;
                if (++count > limit) return -1;
            }
            return count;
        }

        private static int Hex4(string s, int i)
        {
            if (i < 0 || i > s.Length - 4) return -1;
            int number = 0;
            for (int end = i + 4; i < end; i++)
            {
                char ch = s[i];
                int digit = ch >= '0' && ch <= '9' ? ch - '0' :
                    ch >= 'a' && ch <= 'f' ? ch - 'a' + 10 :
                    ch >= 'A' && ch <= 'F' ? ch - 'A' + 10 : -1;
                if (digit < 0) return -1;
                number = (number << 4) | digit;
            }
            return number;
        }

        internal static bool ValidRaw(string raw)
        {
            if (CountScalars(raw, 1024) <= 0) return false;
            bool inside = false;
            for (int i = 0; i < raw.Length; i++)
            {
                char ch = raw[i];
                if (ch == '"') { inside = !inside; continue; }
                if (!inside || ch != '\\') continue;
                if (++i == raw.Length) return false;
                if (raw[i] != 'u') continue; // escaped quote/backslash cannot open another escape
                int first = Hex4(raw, i + 1);
                if (first < 0 || (first >= 0xDC00 && first <= 0xDFFF)) return false;
                i += 4;
                if (first < 0xD800 || first > 0xDBFF) continue;
                if (i + 6 >= raw.Length || raw[i + 1] != '\\' || raw[i + 2] != 'u') return false;
                int second = Hex4(raw, i + 3);
                if (second < 0xDC00 || second > 0xDFFF) return false;
                i += 6;
            }
            return !inside; // the serializer checks remaining JSON grammar
        }
    }
}
