using System.Collections.Generic;
using System.Globalization;
using System.Text;

// JSON null is an ordinary value in this domain: it can appear as any object
// member or array element. Typing the containers as Dictionary<string, object?>
// would be strictly accurate but would push that nullability onto every caller
// for no safety gain, since every read already goes through the Get* helpers,
// which null-check. Annotations stay meaningful; only the warnings are off, and
// only in this file.
#nullable disable warnings

namespace KSPClub
{
    /// <summary>
    /// A small, dependency-free JSON reader and writer.
    ///
    /// KSP's Mono runtime has no dependable JSON support, Unity's JsonUtility
    /// cannot express the relay's dynamic shapes, and pulling in Newtonsoft
    /// would mean shipping another assembly. The live protocol is small, so a
    /// few hundred lines here is cheaper than any of those.
    ///
    /// Deliberately free of any KSP or Unity reference so it can be compiled
    /// and tested on its own.
    ///
    /// Parsed values map to:  object -> Dictionary&lt;string, object&gt;,
    /// array -> List&lt;object&gt;, string -> string, number -> double,
    /// true/false -> bool, null -> null.
    /// </summary>
    public static class MiniJson
    {
        // ------------------------------------------------------------ parsing

        /// <summary>Parse JSON text. Returns null if the text is not valid.</summary>
        public static object? Parse(string? text)
        {
            if (string.IsNullOrEmpty(text)) return null;
            int i = 0;
            try
            {
                object value = ParseValue(text, ref i);
                SkipWhitespace(text, ref i);
                return i == text.Length ? value : null;
            }
            catch (System.Exception)
            {
                return null;
            }
        }

        /// <summary>Parse and return a dictionary, or null if it is not an object.</summary>
        public static Dictionary<string, object>? ParseObject(string? text)
            => Parse(text) as Dictionary<string, object>;

        private static object? ParseValue(string s, ref int i)
        {
            SkipWhitespace(s, ref i);
            if (i >= s.Length) throw new System.FormatException("unexpected end");

            char c = s[i];
            switch (c)
            {
                case '{': return ParseObjectBody(s, ref i);
                case '[': return ParseArrayBody(s, ref i);
                case '"': return ParseString(s, ref i);
                case 't': Expect(s, ref i, "true");  return true;
                case 'f': Expect(s, ref i, "false"); return false;
                case 'n': Expect(s, ref i, "null");  return null;
                default:  return ParseNumber(s, ref i);
            }
        }

        private static Dictionary<string, object> ParseObjectBody(string s, ref int i)
        {
            var result = new Dictionary<string, object>();
            i++;                                   // consume '{'
            SkipWhitespace(s, ref i);

            if (i < s.Length && s[i] == '}') { i++; return result; }

            while (true)
            {
                SkipWhitespace(s, ref i);
                if (i >= s.Length || s[i] != '"')
                    throw new System.FormatException("expected key");

                string key = ParseString(s, ref i);
                SkipWhitespace(s, ref i);

                if (i >= s.Length || s[i] != ':')
                    throw new System.FormatException("expected ':'");
                i++;

                result[key] = ParseValue(s, ref i);
                SkipWhitespace(s, ref i);

                if (i >= s.Length) throw new System.FormatException("unterminated object");
                if (s[i] == ',') { i++; continue; }
                if (s[i] == '}') { i++; return result; }
                throw new System.FormatException("expected ',' or '}'");
            }
        }

        private static List<object> ParseArrayBody(string s, ref int i)
        {
            var result = new List<object>();
            i++;                                   // consume '['
            SkipWhitespace(s, ref i);

            if (i < s.Length && s[i] == ']') { i++; return result; }

            while (true)
            {
                result.Add(ParseValue(s, ref i));
                SkipWhitespace(s, ref i);

                if (i >= s.Length) throw new System.FormatException("unterminated array");
                if (s[i] == ',') { i++; continue; }
                if (s[i] == ']') { i++; return result; }
                throw new System.FormatException("expected ',' or ']'");
            }
        }

        private static string ParseString(string s, ref int i)
        {
            i++;                                   // consume opening quote
            var sb = new StringBuilder();

            while (i < s.Length)
            {
                char c = s[i++];
                if (c == '"') return sb.ToString();

                if (c != '\\') { sb.Append(c); continue; }

                if (i >= s.Length) break;
                char esc = s[i++];
                switch (esc)
                {
                    case '"':  sb.Append('"');  break;
                    case '\\': sb.Append('\\'); break;
                    case '/':  sb.Append('/');  break;
                    case 'b':  sb.Append('\b'); break;
                    case 'f':  sb.Append('\f'); break;
                    case 'n':  sb.Append('\n'); break;
                    case 'r':  sb.Append('\r'); break;
                    case 't':  sb.Append('\t'); break;
                    case 'u':
                        if (i + 4 > s.Length) throw new System.FormatException("bad \\u");
                        sb.Append((char)int.Parse(
                            s.Substring(i, 4), NumberStyles.HexNumber,
                            CultureInfo.InvariantCulture));
                        i += 4;
                        break;
                    default:
                        throw new System.FormatException("bad escape");
                }
            }
            throw new System.FormatException("unterminated string");
        }

        private static double ParseNumber(string s, ref int i)
        {
            int start = i;
            if (i < s.Length && (s[i] == '-' || s[i] == '+')) i++;
            while (i < s.Length && (char.IsDigit(s[i]) || s[i] == '.' ||
                                    s[i] == 'e' || s[i] == 'E' ||
                                    s[i] == '-' || s[i] == '+'))
                i++;

            if (i == start) throw new System.FormatException("expected number");

            return double.Parse(s.Substring(start, i - start),
                NumberStyles.Float, CultureInfo.InvariantCulture);
        }

        private static void Expect(string s, ref int i, string literal)
        {
            if (i + literal.Length > s.Length ||
                string.CompareOrdinal(s, i, literal, 0, literal.Length) != 0)
                throw new System.FormatException("expected " + literal);
            i += literal.Length;
        }

        private static void SkipWhitespace(string s, ref int i)
        {
            while (i < s.Length && (s[i] == ' ' || s[i] == '\t' ||
                                    s[i] == '\n' || s[i] == '\r'))
                i++;
        }

        // ------------------------------------------------------- typed access

        public static string GetString(Dictionary<string, object>? node, string key,
                                       string fallback = "")
        {
            if (node == null || !node.TryGetValue(key, out object? v) || v == null)
                return fallback;
            return v as string ?? Stringify(v);
        }

        public static double GetDouble(Dictionary<string, object>? node, string key,
                                       double fallback = 0)
        {
            if (node == null || !node.TryGetValue(key, out object? v) || v == null)
                return fallback;
            if (v is double d) return d;
            if (v is bool) return fallback;
            double parsed;
            return double.TryParse(v as string ?? "", NumberStyles.Float,
                CultureInfo.InvariantCulture, out parsed) ? parsed : fallback;
        }

        public static List<object> GetList(Dictionary<string, object>? node, string key)
        {
            if (node == null || !node.TryGetValue(key, out object? v)) return new List<object>();
            return v as List<object> ?? new List<object>();
        }

        // ------------------------------------------------------------ writing

        /// <summary>Serialise a dictionary/list/primitive tree to JSON text.</summary>
        public static string Stringify(object? value)
        {
            var sb = new StringBuilder();
            Write(sb, value);
            return sb.ToString();
        }

        private static void Write(StringBuilder sb, object? value)
        {
            if (value == null) { sb.Append("null"); return; }

            if (value is string str) { WriteString(sb, str); return; }
            if (value is bool b) { sb.Append(b ? "true" : "false"); return; }

            if (value is Dictionary<string, object> map)
            {
                sb.Append('{');
                bool first = true;
                foreach (var kv in map)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    WriteString(sb, kv.Key);
                    sb.Append(':');
                    Write(sb, kv.Value);
                }
                sb.Append('}');
                return;
            }

            if (value is IEnumerable<object> list)
            {
                sb.Append('[');
                bool first = true;
                foreach (object? item in list)
                {
                    if (!first) sb.Append(',');
                    first = false;
                    Write(sb, item);
                }
                sb.Append(']');
                return;
            }

            // Numbers. Invariant culture matters: a comma decimal separator
            // would produce JSON the relay cannot read.
            if (value is double dv)
            {
                sb.Append(IsFinite(dv) ? dv.ToString("R", CultureInfo.InvariantCulture) : "0");
                return;
            }
            if (value is float fv)
            {
                sb.Append(IsFinite(fv) ? ((double)fv).ToString("R", CultureInfo.InvariantCulture) : "0");
                return;
            }
            if (value is System.IFormattable f)
            {
                sb.Append(f.ToString(null, CultureInfo.InvariantCulture));
                return;
            }

            WriteString(sb, value.ToString());
        }

        private static bool IsFinite(double d)
            => !double.IsNaN(d) && !double.IsInfinity(d);

        private static void WriteString(StringBuilder sb, string s)
        {
            sb.Append('"');
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"':  sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\b': sb.Append("\\b");  break;
                    case '\f': sb.Append("\\f");  break;
                    case '\n': sb.Append("\\n");  break;
                    case '\r': sb.Append("\\r");  break;
                    case '\t': sb.Append("\\t");  break;
                    default:
                        if (c < ' ')
                            sb.Append("\\u").Append(((int)c).ToString("x4"));
                        else
                            sb.Append(c);
                        break;
                }
            }
            sb.Append('"');
        }
    }
}
