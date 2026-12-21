using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.CSharp.Syntax;

internal sealed class ImpactQuery
{
    private readonly List<string> sources = [];
    private readonly List<string> defines = [];
    private readonly List<string> usings = [];
    private const int MaxReferences = 100, MaxCandidates = 40;
    public List<string> ExtraReferences { get; } = [];
    public string? Member { get; private set; }

    public static ImpactQuery? Parse(ReadOnlySpan<string> args)
    {
        var query = new ImpactQuery();
        if (!args.IsEmpty && !args[0].StartsWith("--", StringComparison.Ordinal))
        {
            query.Member = args[0];
            args = args[1..];
        }

        for (var i = 0; i < args.Length; i += 2)
        {
            if (i + 1 == args.Length || args[i + 1].StartsWith("--", StringComparison.Ordinal))
                return null;
            var value = args[i + 1];
            switch (args[i])
            {
                case "--sources-json" when value == "-" && Console.IsInputRedirected:
                    try
                    {
                        var paths = JsonSerializer.Deserialize<string[]>(Console.OpenStandardInput());
                        if (paths is null || paths.Any(path => string.IsNullOrWhiteSpace(path)
                            || !Path.GetExtension(path).Equals(".cs", StringComparison.OrdinalIgnoreCase))) return null;
                        query.sources.AddRange(paths);
                    }
                    catch (Exception ex) when (ex is JsonException or IOException) { return null; }
                    break;
                case "--source" when Path.GetExtension(value).Equals(".cs", StringComparison.OrdinalIgnoreCase):
                    query.sources.Add(value);
                    break;
                case "--define" when SyntaxFacts.IsValidIdentifier(value):
                    query.defines.Add(value);
                    break;
                case "--using" when value.Split('.').All(SyntaxFacts.IsValidIdentifier):
                    query.usings.Add(value);
                    break;
                case "--reference" when Path.GetExtension(value).Equals(".dll", StringComparison.OrdinalIgnoreCase):
                    query.ExtraReferences.Add(value);
                    break;
                default:
                    return null;
            }
        }

        return query.sources.Count > 0 ? query : null;
    }

    public CSharpCompilation WithSources(CSharpCompilation compilation, List<object> inputs)
    {
        var pathComparer = OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;
        var symbols = defines.Distinct(StringComparer.Ordinal).OrderBy(s => s, StringComparer.Ordinal).ToArray();
        var options = new CSharpParseOptions(LanguageVersion.CSharp13, preprocessorSymbols: symbols);
        var trees = new List<SyntaxTree>();
        foreach (var path in sources.Select(Path.GetFullPath).Distinct(pathComparer).OrderBy(p => p, StringComparer.Ordinal))
        {
            trees.Add(CSharpSyntaxTree.ParseText(File.ReadAllText(path), options, path));
            inputs.Add(new { source = path });
        }
        foreach (var define in symbols) inputs.Add(new { define });
        if (usings.Count > 0)
        {
            var names = usings.Distinct(StringComparer.Ordinal).ToArray();
            trees.Add(CSharpSyntaxTree.ParseText(string.Concat(names.Select(n => $"global using {n};\n")), options, "<global usings>"));
            foreach (var name in names) inputs.Add(new { globalUsing = name });
        }
        return compilation.AddSyntaxTrees(trees);
    }

    public (string Status, object Result, int ExitCode) Find(CSharpCompilation compilation, INamedTypeSymbol type)
    {
        ISymbol target = type;
        if (Member is not null)
        {
            var members = type.GetMembers().Where(m => m is not IMethodSymbol { AssociatedSymbol: not null }
                && (m.Name == Member || m.GetDocumentationCommentId() == Member))
                .OrderBy(m => m.GetDocumentationCommentId(), StringComparer.Ordinal).ToArray();
            if (members.Length != 1)
                return (members.Length == 0 ? "not_found" : "ambiguous",
                    new { total = members.Length, candidates = members.Select(Describe) }, 1);
            target = members[0];
        }

        var references = new List<Occurrence>();
        var candidates = new List<Occurrence>();
        foreach (var tree in compilation.SyntaxTrees)
        {
            var model = compilation.GetSemanticModel(tree);
            var seen = new HashSet<Occurrence>();
            foreach (var node in tree.GetRoot().DescendantNodes(descendIntoTrivia: true))
            {
                var anchor = ReferenceAnchor(node);
                if (anchor.RawKind != 0)
                {
                    var info = model.GetSymbolInfo(node);
                    if (Matches(info.Symbol, target))
                        Add(references, "reference", anchor);
                    else if (info.Symbol is null && info.CandidateSymbols.Any(s => Matches(s, target)))
                        Add(candidates, "candidate", anchor, info.CandidateReason.ToString());
                    else if (node is ImplicitObjectCreationExpressionSyntax && target is INamedTypeSymbol
                        && Matches(model.GetTypeInfo(node).Type, target))
                        Add(references, "reference", anchor);
                }

                var declaration = DeclarationAnchor(node);
                if (declaration.RawKind != 0)
                {
                    for (var symbol = OverriddenMember(model.GetDeclaredSymbol(node));
                        symbol is not null; symbol = OverriddenMember(symbol))
                    {
                        if (Matches(symbol, target))
                        {
                            Add(references, "override", declaration);
                            break;
                        }
                    }
                }
            }

            void Add(List<Occurrence> results, string kind, SyntaxToken token, string? reason = null)
            {
                // Use physical locations so #line directives cannot change the path or offsets.
                var occurrence = new Occurrence(kind, Position(token.GetLocation()), reason);
                if (seen.Add(occurrence)) results.Add(occurrence);
            }
        }

        var errors = compilation.GetDiagnostics().Where(d => d.Severity == DiagnosticSeverity.Error)
            .OrderBy(d => d.Location.SourceTree?.FilePath, StringComparer.Ordinal)
            .ThenBy(d => d.Location.SourceSpan.Start).ThenBy(d => d.Id, StringComparer.Ordinal).ToArray();
        var result = new
        {
            symbol = Describe(target),
            total = references.Count,
            // Complete even when the list below is cut, so no file with a caller is missed.
            files = references.GroupBy(o => o.location.path).OrderBy(g => g.Key, StringComparer.Ordinal)
                .Select(g => new { path = g.Key, count = g.Count() }),
            references = Ordered(references).Take(MaxReferences),
            candidateTotal = candidates.Count,
            candidates = Ordered(candidates).Take(MaxCandidates),
            errorTotal = errors.Length,
            diagnostics = errors.Take(50).Select(d => new
            {
                id = d.Id,
                message = d.GetMessage(System.Globalization.CultureInfo.InvariantCulture),
                location = d.Location.IsInSource ? Position(d.Location) : null
            })
        };
        return errors.Length == 0 ? ("ok", result, 0) : ("incomplete_compilation", result, 2);
    }

    private static object Describe(ISymbol symbol) => new
    {
        name = symbol.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat),
        kind = symbol.Kind.ToString(),
        documentationId = symbol.GetDocumentationCommentId(),
        assembly = symbol.ContainingAssembly.Name
    };

    private static bool Matches(ISymbol? actual, ISymbol target)
    {
        if (actual is IAliasSymbol alias) actual = alias.Target;
        if (actual is IMethodSymbol { ReducedFrom: not null } method) actual = method.ReducedFrom;
        return SymbolEqualityComparer.Default.Equals(actual?.OriginalDefinition, target.OriginalDefinition);
    }

    private static ISymbol? OverriddenMember(ISymbol? symbol) => symbol switch
    {
        IMethodSymbol method => method.OverriddenMethod,
        IPropertySymbol property => property.OverriddenProperty,
        IEventSymbol evt => evt.OverriddenEvent,
        _ => null
    };

    private static SyntaxToken ReferenceAnchor(SyntaxNode node) => node switch
    {
        SimpleNameSyntax name => name.Identifier,
        ObjectCreationExpressionSyntax creation => creation.NewKeyword,
        ImplicitObjectCreationExpressionSyntax creation => creation.NewKeyword,
        ConstructorInitializerSyntax initializer => initializer.ThisOrBaseKeyword,
        AttributeSyntax attribute => attribute.Name.GetLastToken(),
        ElementAccessExpressionSyntax element => element.ArgumentList.OpenBracketToken,
        ElementBindingExpressionSyntax binding => binding.ArgumentList.OpenBracketToken,
        BinaryExpressionSyntax binary => binary.OperatorToken,
        AssignmentExpressionSyntax assignment => assignment.OperatorToken,
        PrefixUnaryExpressionSyntax unary => unary.OperatorToken,
        PostfixUnaryExpressionSyntax unary => unary.OperatorToken,
        CastExpressionSyntax cast => cast.OpenParenToken,
        CrefSyntax cref => cref.GetFirstToken(),
        _ => default
    };

    private static SyntaxToken DeclarationAnchor(SyntaxNode node) => node switch
    {
        MethodDeclarationSyntax method => method.Identifier,
        PropertyDeclarationSyntax property => property.Identifier,
        IndexerDeclarationSyntax indexer => indexer.ThisKeyword,
        EventDeclarationSyntax evt => evt.Identifier,
        VariableDeclaratorSyntax variable when variable.Parent?.Parent is EventFieldDeclarationSyntax => variable.Identifier,
        _ => default
    };

    private static SourcePosition Position(Location location)
    {
        var span = location.GetLineSpan();
        return new SourcePosition(span.Path, span.StartLinePosition.Line + 1, span.StartLinePosition.Character + 1,
            span.EndLinePosition.Line + 1, span.EndLinePosition.Character + 1);
    }

    private static IEnumerable<Occurrence> Ordered(IEnumerable<Occurrence> occurrences) =>
        occurrences.OrderBy(o => o.location.path, StringComparer.Ordinal).ThenBy(o => o.location.line)
            .ThenBy(o => o.location.column).ThenBy(o => o.kind, StringComparer.Ordinal);

    private sealed record Occurrence(string kind, SourcePosition location, string? candidateReason);
    private sealed record SourcePosition(string path, int line, int column, int endLine, int endColumn);
}
