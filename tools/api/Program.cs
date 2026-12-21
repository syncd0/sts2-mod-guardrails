using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;

const string usage = """
    api <game|baselib|ritsulib> <search|describe|overrides> TYPE [MEMBER]
    api <game|baselib|ritsulib> impact TYPE [MEMBER] (--source FILE ... | --sources-json -) [--reference DLL ...] [--define SYMBOL ...] [--using NAMESPACE ...]
    """;
var inputs = new List<object>();
int Reply(string status, object result, int code = 0)
{
    Console.WriteLine(JsonSerializer.Serialize(new { schema = 1, status, inputs, result }));
    return code;
}

if (args.Length < 3 || args[0] is not ("game" or "baselib" or "ritsulib")
    || args[1] is not ("search" or "describe" or "overrides" or "impact") || args.Any(string.IsNullOrWhiteSpace))
    return Reply("usage", usage, 2);

var action = args[1];
var impact = action == "impact" ? ImpactQuery.Parse(args.AsSpan(3)) : null;
if (action switch
    {
        "impact" => impact is null,
        "search" => args.Length != 3,
        _ => args.Length > 4
    })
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
    if (args[0] == "ritsulib")
    {
        Add("RITSULIB_DIR", "STS2-RitsuLib", "STS2-RitsuLib.Runtime", "STS2-RitsuLib.Shared");
        // The main assembly forwards types to the other modules (Settings, Ui), so load whatever is there.
        files.AddRange(Directory.GetFiles(Path.GetDirectoryName(files[^1])!, "STS2-RitsuLib.*.dll")
            .Order(StringComparer.Ordinal).Except(files).ToArray());
    }

    // Read metadata only. Never load the game or run a mod's MSBuild targets.
    var refs = files.Select(path => MetadataReference.CreateFromFile(path)).ToArray();
    var runtime = Path.GetDirectoryName(typeof(object).Assembly.Location)!;
    // Prefer the reference assemblies a real build uses. The runtime's own assemblies expose extra internal
    // namespaces (such as Swift) that clash with game types. Some SDK packages do not include the pack.
    var packs = Path.Combine(runtime, "..", "..", "..", "packs", "Microsoft.NETCore.App.Ref");
    var pack = !Directory.Exists(packs) ? null : Directory.GetDirectories(packs, $"{Environment.Version.Major}.*")
        .Select(dir => Path.Combine(dir, "ref", $"net{Environment.Version.Major}.0"))
        .Where(Directory.Exists).Order(StringComparer.Ordinal).LastOrDefault();
    // Windows also ships native System.*.dll files here. Only use managed
    // assemblies selected by the host, scoped to the shared runtime directory.
    if (AppContext.GetData("TRUSTED_PLATFORM_ASSEMBLIES") is not string platform)
        return Reply("invalid_reference", "No runtime assembly list available", 2);
    var comparer = OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;
    var system = pack is not null
        ? Directory.GetFiles(pack, "*.dll").Select(path => MetadataReference.CreateFromFile(path))
        : platform.Split(Path.PathSeparator, StringSplitOptions.RemoveEmptyEntries)
        .Where(path => comparer.Equals(Path.GetDirectoryName(path), runtime)
            && Path.GetFileName(path).StartsWith("System.", StringComparison.Ordinal))
        .Distinct(comparer)
        .Select(path => MetadataReference.CreateFromFile(path));
    PortableExecutableReference[] extra = impact is null ? [] : impact.ExtraReferences
        .Select(Path.GetFullPath).Distinct().Where(path => !files.Contains(path))
        .Select(path => MetadataReference.CreateFromFile(path)).ToArray();
    if (impact is not null && pack is null)
    {
        var additionalSystem = new[] { "mscorlib.dll", "netstandard.dll", "Microsoft.CSharp.dll" }
            .Select(name => Path.Combine(runtime, name)).Where(File.Exists)
            .Select(path => MetadataReference.CreateFromFile(path));
        system = system.Concat(additionalSystem);
    }
    var compilation = CSharpCompilation.Create("Query", references: refs.Concat(system).Concat(extra),
        options: new CSharpCompilationOptions(OutputKind.DynamicallyLinkedLibrary, allowUnsafe: true));
    var assemblies = new List<IAssemblySymbol>();
    foreach (var reference in refs)
    {
        if (compilation.GetAssemblyOrModuleSymbol(reference) is not IAssemblySymbol assembly ||
            !string.Equals(assembly.Name, Path.GetFileNameWithoutExtension(reference.FilePath), StringComparison.OrdinalIgnoreCase))
            return Reply("invalid_reference", reference.FilePath!, 2);
        inputs.Add(new { assembly = assembly.Identity.ToString(), path = reference.FilePath });
        assemblies.Add(assembly);
    }

    foreach (var reference in extra)
    {
        if (compilation.GetAssemblyOrModuleSymbol(reference) is not IAssemblySymbol assembly)
            return Reply("invalid_reference", reference.FilePath!, 2);
        inputs.Add(new { assembly = assembly.Identity.ToString(), path = reference.FilePath });
    }

    var query = args[2];
    string? assemblyName = null;
    var types = assemblies.SelectMany(a => Types(a.GlobalNamespace));
    if (impact is not null)
    {
        try { compilation = impact.WithSources(compilation, inputs); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException)
        {
            return Reply("invalid_source", ex.Message, 2);
        }
        types = types.Concat(Types(compilation.Assembly.GlobalNamespace, publicOnly: false));
        var separator = query.IndexOf("::", StringComparison.Ordinal);
        if (separator >= 0)
        {
            assemblyName = query[..separator];
            query = query[(separator + 2)..];
            if (string.IsNullOrWhiteSpace(assemblyName) || string.IsNullOrWhiteSpace(query))
                return Reply("usage", usage, 2);
        }
    }

    var matches = types
        .Where(t => action == "search" ? t.ToDisplayString().Contains(query, StringComparison.OrdinalIgnoreCase)
            : (assemblyName is null || t.ContainingAssembly.Name == assemblyName)
                && (t.Name == query || t.ToDisplayString() == query))
        .OrderBy(t => t.ToDisplayString(), StringComparer.Ordinal).ToList();
    var candidates = matches.Take(40).Select(t => new { name = t.ToDisplayString(), assembly = t.ContainingAssembly.Name });
    if (action == "search" || matches.Count != 1)
    {
        var status = matches.Count == 0 ? "not_found" : action == "search" ? "ok" : "ambiguous";
        return Reply(status, new { total = matches.Count, candidates }, status == "ok" ? 0 : 1);
    }

    var type = matches.Single();
    if (impact is not null)
    {
        var (status, result, exitCode) = impact.Find(compilation, type);
        return Reply(status, result, exitCode);
    }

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

static IEnumerable<INamedTypeSymbol> Types(INamespaceOrTypeSymbol parent, bool publicOnly = true)
{
    foreach (var member in parent.GetMembers())
    {
        if (member is INamespaceSymbol ns)
        {
            foreach (var child in Types(ns, publicOnly)) yield return child;
        }
        else if (member is INamedTypeSymbol type && (!publicOnly || type.DeclaredAccessibility == Accessibility.Public))
        {
            yield return type;
            foreach (var child in Types(type, publicOnly)) yield return child;
        }
    }
}
