using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

const string usage = "api <game|baselib|ritsulib> <search|describe|overrides> TYPE [MEMBER]";
var inputs = new List<object>();
int Reply(string status, object result, int code = 0)
{
    Console.WriteLine(JsonSerializer.Serialize(new { schema = 1, status, inputs, result }));
    return code;
}

if (args.Length is < 3 or > 4 || args[0] is not ("game" or "baselib" or "ritsulib")
    || args[1] is not ("search" or "describe" or "overrides")
    || args.Any(string.IsNullOrWhiteSpace) || (args[1] == "search" && args.Length != 3))
    return Reply("usage", usage, 2);

try
{
    var files = new List<string>();
    void Add(string variable, params string[] names)
    {
        var dir = Environment.GetEnvironmentVariable(variable);
        if (string.IsNullOrWhiteSpace(dir))
            throw new InvalidOperationException($"Set {variable} using tools/env.sh or tools/env.ps1");
        foreach (var name in names)
            files.Add(Path.GetFullPath(Path.Combine(dir, name + ".dll")));
    }

    Add("STS2_REF_DIR", "sts2", "0Harmony", "GodotSharp");
    if (args[0] == "baselib") Add("BASELIB_DIR", "BaseLib");
    if (args[0] == "ritsulib") Add("RITSULIB_DIR", "STS2-RitsuLib", "STS2-RitsuLib.Runtime", "STS2-RitsuLib.Shared");

    // Read metadata only. Never load the game or run a mod's MSBuild targets.
    var refs = files.Select(path => MetadataReference.CreateFromFile(path)).ToArray();
    var runtime = Path.GetDirectoryName(typeof(object).Assembly.Location)!;
    var system = Directory.EnumerateFiles(runtime, "System.*.dll")
        .Select(path => MetadataReference.CreateFromFile(path));
    var compilation = CSharpCompilation.Create("Query", references: refs.Concat(system));
    var assemblies = new List<IAssemblySymbol>();
    foreach (var reference in refs)
    {
        if (compilation.GetAssemblyOrModuleSymbol(reference) is not IAssemblySymbol assembly ||
            !string.Equals(assembly.Name, Path.GetFileNameWithoutExtension(reference.FilePath), StringComparison.OrdinalIgnoreCase))
            return Reply("invalid_reference", reference.FilePath!, 2);
        inputs.Add(new { assembly = assembly.Identity.ToString(), path = reference.FilePath });
        assemblies.Add(assembly);
    }

    var query = args[2];
    var action = args[1];
    var matches = assemblies.SelectMany(a => Types(a.GlobalNamespace))
        .Where(t => action == "search" ? t.ToDisplayString().Contains(query, StringComparison.OrdinalIgnoreCase)
            : t.Name == query || t.ToDisplayString() == query)
        .OrderBy(t => t.ToDisplayString(), StringComparer.Ordinal).ToList();
    var candidates = matches.Take(40).Select(t => new { name = t.ToDisplayString(), assembly = t.ContainingAssembly.Name });
    if (action == "search" || matches.Count != 1)
    {
        var status = matches.Count == 0 ? "not_found" : action == "search" ? "ok" : "ambiguous";
        return Reply(status, new { total = matches.Count, candidates }, status == "ok" ? 0 : 1);
    }

    var type = matches.Single();
    var format = new SymbolDisplayFormat(typeQualificationStyle: SymbolDisplayTypeQualificationStyle.NameAndContainingTypesAndNamespaces, propertyStyle: SymbolDisplayPropertyStyle.ShowReadWriteDescriptor, miscellaneousOptions: SymbolDisplayMiscellaneousOptions.UseSpecialTypes | SymbolDisplayMiscellaneousOptions.EscapeKeywordIdentifiers)
        .WithMemberOptions(SymbolDisplayMemberOptions.IncludeAccessibility |
            SymbolDisplayMemberOptions.IncludeType | SymbolDisplayMemberOptions.IncludeParameters | SymbolDisplayMemberOptions.IncludeModifiers |
            SymbolDisplayMemberOptions.IncludeRef | SymbolDisplayMemberOptions.IncludeConstantValue)
        .WithGenericsOptions(SymbolDisplayGenericsOptions.IncludeTypeParameters | SymbolDisplayGenericsOptions.IncludeTypeConstraints)
        .AddParameterOptions(SymbolDisplayParameterOptions.IncludeType | SymbolDisplayParameterOptions.IncludeName | SymbolDisplayParameterOptions.IncludeDefaultValue |
            SymbolDisplayParameterOptions.IncludeParamsRefOut | SymbolDisplayParameterOptions.IncludeExtensionThis)
        .AddMiscellaneousOptions(SymbolDisplayMiscellaneousOptions.IncludeNullableReferenceTypeModifier);
    var members = new List<object>();
    var seen = new HashSet<ISymbol>(SymbolEqualityComparer.Default);
    var visited = new HashSet<ISymbol>(SymbolEqualityComparer.Default);
    for (var current = type; current != null; current = current.BaseType)
    {
        if (current.TypeKind == TypeKind.Error || !visited.Add(current))
            return Reply("unresolved_base", current.ToDisplayString(), 2);
        if (current.SpecialType == SpecialType.System_Object) break;
        foreach (var m in current.GetMembers().OrderBy(m => m.Name, StringComparer.Ordinal))
        {
            if (m.DeclaredAccessibility is not (Accessibility.Public or Accessibility.Protected or Accessibility.ProtectedOrInternal)
                || m is IMethodSymbol { AssociatedSymbol: not null } || m is INamedTypeSymbol
                || (args.Length == 4 && !m.Name.Contains(args[3], StringComparison.OrdinalIgnoreCase))) continue;
            if (action == "overrides")
            {
                if (type.IsSealed || type.TypeKind != TypeKind.Class || m.IsStatic || seen.Contains(m)
                    || !(m.IsAbstract || m.IsVirtual || m.IsOverride)) continue;
                for (ISymbol? parent = m; parent != null; parent = parent switch
                {
                    IMethodSymbol method => method.OverriddenMethod,
                    IPropertySymbol property => property.OverriddenProperty,
                    IEventSymbol evt => evt.OverriddenEvent,
                    _ => null
                }) seen.Add(parent);
                if (m.IsSealed || m is IMethodSymbol { MethodKind: not MethodKind.Ordinary }) continue;
            }
            members.Add(new { owner = current.ToDisplayString(), signature = m.ToDisplayString(format) });
        }
        if (action == "describe") break;
    }
    return Reply("ok", new { name = type.ToDisplayString(), kind = type.TypeKind.ToString(),
        baseType = type.BaseType?.ToDisplayString(), assembly = type.ContainingAssembly.Name,
        total = members.Count, members = members.Take(80) });
}
catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or BadImageFormatException or InvalidOperationException or ArgumentException)
{
    return Reply("invalid_reference", ex.Message, 2);
}

static IEnumerable<INamedTypeSymbol> Types(INamespaceOrTypeSymbol parent)
{
    foreach (var member in parent.GetMembers())
    {
        if (member is INamespaceSymbol ns)
        {
            foreach (var child in Types(ns)) yield return child;
        }
        else if (member is INamedTypeSymbol { DeclaredAccessibility: Accessibility.Public } type)
        {
            yield return type;
            foreach (var child in Types(type)) yield return child;
        }
    }
}
