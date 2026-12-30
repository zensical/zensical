// Copyright (c) 2025-2026 Zensical and contributors

// SPDX-License-Identifier: MIT
// All contributions are certified under the DCO

// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to
// deal in the Software without restriction, including without limitation the
// rights to use, copy, modify, merge, publish, distribute, sublicense, and/or
// sell copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:

// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.

// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NON-INFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
// FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS
// IN THE SOFTWARE.

// ----------------------------------------------------------------------------

//! Workflow definitions.

use percent_encoding::percent_decode_str;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, HashMap};
use std::fs;
use std::hash::{DefaultHasher, Hash, Hasher};
use std::ops::Deref;
use std::str::FromStr;
use std::sync::{Arc, OnceLock};

use zensical_serve::http::Uri;
use zrx::id::matcher::Matcher;
use zrx::id::Id;
use zrx::stream::function::Collection;
use zrx::stream::workflow::Builder;
use zrx::stream::{
    concurrent, Key, Signal, Stream, StreamSetExt, StreamTupleExt, Value,
    Workflow,
};

use crate::compat::mkdocs::plugin::autorefs::UnresolvedAutorefs;
use crate::compat::mkdocs::{
    html,
    links::Links,
    plugin::{
        self, autorefs, awesome_nav, blog, exclude, git_authors,
        git_revision_date_localized, jupyter, literate_nav, llmstxt, meta,
        meta_descriptions, minify, mkdocstrings, nav_weight, optimize, privacy,
        redirects, rss, search, social, tags,
    },
    resource,
};
use crate::config::{plugins::JupyterPlugin, Config};
use crate::path::{PathError, SitePath, SourcePath};
use crate::python::{Anchors, Issues, References, SharedReferences};
use crate::structure::document::DocumentHeader;
use crate::structure::dynamic::Dynamic;
use crate::structure::markdown::Markdown;
use crate::structure::nav::{Navigation, NavigationResolution};
use crate::structure::page::{Page, PageDescriptor, PageOrigin, PageRoute};
use crate::template::Template;
use crate::watcher::Source;

mod cached;
pub(crate) mod output;

use cached::cached;

// ----------------------------------------------------------------------------
// Structs
// ----------------------------------------------------------------------------

/// Main module.
///
/// With the advent of the module system at the beginning of April 2026, we can
/// start our journey to migrate all logic into modules. We now move the entire
/// build process into a single module, and then factor out functionality into
/// smaller, logically self-contained units. This approach ensures that we can
/// ship the module system as fast as possible, allowing us to work on feature
/// parity, while testing the module system in a real-world codebase.
#[derive(Debug)]
struct Main {
    /// Configuration.
    config: Config,
    /// Strict mode.
    strict: bool,
    /// Whether the retained workflow serves live updates.
    serve: bool,
    /// Metadata pipeline shared with source admission.
    meta: meta::Meta,
    /// File exclusion shared by documentation and resource processing.
    exclude: exclude::Exclude,
    /// Privacy state shared by resources and rendered HTML.
    privacy: privacy::Privacy,
    /// Image optimization shared by local and downloaded assets.
    optimize: optimize::Optimize,
    /// Git dates are resolved before Markdown rendering and template caching.
    git_revision_dates: git_revision_date_localized::GitRevisionDates,
    /// Git authorship is resolved before Markdown and template caching.
    git_authors: git_authors::GitAuthors,
}

/// File input enriched with immutable facts for the current revision.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Input {
    /// Source supplied by the file provider.
    source: Source,
    /// Metadata files parsed once and shared by every page in the revision.
    metadata: Arc<meta::Index>,
}

impl Value for Input {}

/// The initial documentation scan and its derived page work are complete.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SourcesReady;

impl Value for SourcesReady {}

/// Immutable build configuration supplied through the workflow data plane.
#[derive(Clone, Debug)]
pub struct Configuration {
    /// Fully resolved project configuration.
    config: Arc<Config>,
    /// Whether warnings fail this build.
    strict: bool,
}

impl Value for Configuration {}

impl Configuration {
    /// Creates the configuration fact for one workflow lifetime.
    pub fn new(config: Config, strict: bool) -> Self {
        Self {
            config: Arc::new(config),
            strict,
        }
    }
}

impl Input {
    /// Enriches one provider source with revision-local metadata facts.
    pub fn new(source: Source, metadata: Arc<meta::Index>) -> Self {
        Self { source, metadata }
    }
}

impl Deref for Input {
    type Target = Source;

    fn deref(&self) -> &Self::Target {
        &self.source
    }
}

/// Page render input retained after site-wide settlement.
#[derive(Clone, Debug, PartialEq, Eq)]
struct SitePage {
    /// Page passed to the template renderer.
    page: Page,
    /// Page-local autorefs replaced with stable slots.
    autorefs: Arc<autorefs::References>,
    /// Whether a description was generated from the first paragraph.
    meta_description_generated: bool,
}

impl Value for SitePage {}

/// Complete page collection exposed to static and extra templates.
#[derive(Clone, Debug)]
struct TemplatePages(Arc<Vec<Page>>);

impl Value for TemplatePages {}

/// Source paths shared across pages during reference validation.
#[derive(Clone, Debug, PartialEq, Eq)]
struct SourcePaths(Arc<Vec<String>>);

impl Value for SourcePaths {}

// ----------------------------------------------------------------------------

/// Rendered page artifact paired with its validation facts.
#[derive(Clone, Debug)]
struct RenderedSitePage {
    /// Removal-aware, source-owned output artifact.
    artifact: output::Artifact,
    /// Autorefs that could not be resolved in this revision.
    unresolved: UnresolvedAutorefs,
    /// Downloads retained by this rendered page.
    assets: privacy::Assets,
    /// Final HTML description retained for optional CSV export.
    description: Option<meta_descriptions::Document>,
}

impl Value for RenderedSitePage {}

// ----------------------------------------------------------------------------

/// Page-local work paired with revision-settled shared rendering facts.
#[derive(Clone, Debug)]
struct PageRender {
    /// Page and its unresolved autoref slots.
    input: SitePage,
    /// Navigation for the current page relation.
    nav: Navigation,
    /// Autoref registry for the current page relation.
    autorefs: autorefs::Registry,
    /// Asset-projected template configuration.
    project: Arc<crate::config::Project>,
    /// Stable asset mapping hash for the template cache key.
    asset_hash: u64,
    /// Page-local social metadata inserted after template rendering.
    social: social::Metadata,
}

impl Value for PageRender {}

// ----------------------------------------------------------------------------

/// Cached output of rendering one Markdown source.
#[derive(Clone, Debug, Serialize, Deserialize)]
struct RenderedMarkdown {
    /// Stable logical owner and edit provenance.
    origin: PageOrigin,
    /// Route computed once before Markdown rendering.
    route: PageRoute,
    /// Module-owned fields flattened into the template-facing page object.
    properties: BTreeMap<String, Dynamic>,
    /// Module-owned top-level template variables.
    variables: BTreeMap<String, Dynamic>,
    /// Rendered Markdown consumed by page construction.
    markdown: Markdown,
    /// The effective page title is retained after Markdown and macro rendering.
    title: String,
    /// The configured navigation title is retained after macro rendering.
    navigation_title: Option<String>,
    /// Facts extracted by the shared MkDocs-compatible HTML pass.
    html: plugin::HtmlFacts,
}

impl Value for RenderedMarkdown {}

// ----------------------------------------------------------------------------

/// Page plus compatibility facts derived from the same Markdown render.
#[derive(Clone, Debug, PartialEq, Eq)]
struct RenderedPage {
    /// Page consumed by site-wide and page-local branches.
    page: Page,
    /// HTML compatibility facts revision-aligned with the page.
    html: plugin::HtmlFacts,
}

impl Value for RenderedPage {}

/// A source page's URL spellings and its configured published route.
#[derive(Clone, Debug, PartialEq, Eq)]
struct RoutedLink {
    /// Encoded source URLs and routes produced by Markdown link resolution.
    sources: Vec<String>,
    /// Decoded spellings used by unescaped source links.
    decoded: Vec<String>,
    /// Route where the page is actually published.
    published: String,
}

impl Value for RoutedLink {}

// ----------------------------------------------------------------------------

// ----------------------------------------------------------------------------
// Implementations
// ----------------------------------------------------------------------------

impl Main {
    /// Initializes the module.
    #[allow(clippy::too_many_lines)]
    fn setup(&self, ctx: &mut Builder<Id>) {
        let inputs = ctx.input::<Input>();
        let files = self.exclude.sources(&inputs);
        let configuration = ctx.input::<Configuration>();
        let sources_ready = ctx.input::<SourcesReady>();
        validate_extra_templates(
            &self.config,
            self.strict,
            &sources_ready,
            &inputs,
        );
        let minify = minify::Minify::new(&self.config, self.optimize.clone());
        let privacy = self.privacy.clone();

        // Set up workflow to process static assets and Markdown files.
        let sources = files.map(|input: &Input| input.source.clone());
        let resources =
            resource::Resources::new(&self.config, &self.meta, self.serve)
                .setup(resource::Dependencies { sources: &sources });
        let resources = self.exclude.resources(&resources);
        let (resources, resource_assets) = privacy.resources(&resources);
        let assets =
            minify.setup(minify::Dependencies { resources: &resources });
        let assets = privacy.project(&assets, &resource_assets);
        let inclusion = self.config.inclusion.clone();
        let docs = self.config.project.docs_dir.clone();
        let serve = self.serve;
        // Control files are retained in sources for navigation and metadata.
        // Only published files are passed to Markdown and extra templates.
        let files = files.filter_map(move |id: &Id, input: &Input| {
            Ok::<_, anyhow::Error>(
                (id.context() != docs
                    || inclusion.is_included(&id.location(), serve)?)
                .then(|| input.clone()),
            )
        });
        let documents = read_documents(&self.config, &files);
        let plugins = plugin::Settings::new(&self.config, self.serve);
        let blogs = plugins.blog.clone();
        let blog = setup_blog(&blogs, &documents, &sources);
        let view_pages = blog.view_pages;
        let ordered_views = blog.views;
        let posts = blog.posts;
        let markdown = self.git_revision_dates.setup(&blog.pages, &sources);
        let markdown = self.git_authors.setup(&markdown, &sources);

        // Redirects depend on routes, not rendered Markdown. Settle their
        // compact input independently so they can proceed concurrently with
        // the Python rendering branch.
        let routes = markdown.map(|input: &PageDescriptor| input.route.clone());
        let redirect_settings =
            configuration.map(|configuration: &Configuration| {
                redirects::Settings::new(
                    &configuration.config,
                    configuration.strict,
                )
            });
        redirects::Redirects.setup(redirects::Dependencies {
            settings: &redirect_settings,
            routes: &routes,
        });

        let rendered = process_markdown(&self.config, &plugins, &markdown);

        // Navigation needs the final titles derived from Markdown.
        let provisional = generate_page(&self.config, &rendered);
        // Published post links must be resolved before blog excerpts are
        // derived from page content and rebased for their containing views.
        let provisional = if blogs.is_empty() {
            provisional
        } else {
            apply_routed_links(&self.config, &provisional, &markdown)
        };
        let provisional_page =
            provisional.map(|rendered: &RenderedPage| rendered.page.clone());
        let navigation_page =
            blogs.navigation_pages(&provisional_page, &view_pages);
        let autorefs = if plugins.autorefs.records_backlinks() {
            None
        } else {
            let autorefs_input = provisional.map(autorefs_page_input);
            Some(
                plugins
                    .autorefs
                    .setup(autorefs::Dependencies { pages: &autorefs_input }),
            )
        };
        let resolution = resolve_navigation(
            &self.config,
            self.strict,
            &blogs,
            &sources,
            &navigation_page,
            &provisional_page,
            &view_pages,
        );
        let blog_patches = blogs.patches(
            &provisional_page,
            &posts,
            &resources,
            &view_pages,
            &ordered_views,
            &resolution,
        );
        let nav = resolution
            .map(|value: &NavigationResolution| value.navigation.clone());
        let rendered_page = apply_navigation(&provisional, &resolution);
        let rendered_page = apply_blog(&rendered_page, &blog_patches);
        let notebooks = self
            .config
            .project
            .plugins
            .jupyter
            .as_ref()
            .is_some_and(JupyterPlugin::is_enabled);
        let rendered_page = if blogs.is_empty() && !notebooks {
            rendered_page
        } else {
            apply_routed_links(&self.config, &rendered_page, &markdown)
        };
        let rendered_page = apply_tags(&plugins.tags, &rendered_page);
        let autorefs = if let Some(autorefs) = autorefs {
            autorefs
        } else {
            // Backlink breadcrumbs depend on final navigation titles and the
            // effective ToC, so collect them from one complete snapshot.
            let backlinks = rendered_page.map(autorefs_backlink_input);
            plugins
                .autorefs
                .setup_backlinks(autorefs::BacklinkDependencies {
                    pages: &backlinks,
                    navigation: &nav,
                })
        };
        let page =
            rendered_page.map(|rendered: &RenderedPage| rendered.page.clone());
        let site_page = rendered_page.map(|rendered: &RenderedPage| SitePage {
            page: rendered.page.clone(),
            autorefs: rendered.html.autorefs.clone(),
            meta_description_generated: rendered
                .html
                .meta_description_generated,
        });
        let search_document =
            rendered_page.filter_map(|rendered: &RenderedPage| {
                (!rendered.html.search.is_empty()).then(|| {
                    search::Document::new(
                        &rendered.page,
                        rendered.html.search.clone(),
                    )
                })
            });
        plugins.search.setup(search::Dependencies {
            documents: &search_document,
            navigation: &nav,
        });
        let mkdocstrings = mkdocstrings::Mkdocstrings::new(&self.config);
        mkdocstrings.setup(mkdocstrings::Dependencies { navigation: &nav });
        let social = social::Social::new(&self.config, self.serve, self.strict);
        let social_metadata = social.setup(social::Dependencies {
            pages: &page,
            sources: &sources,
        });
        let rss_documents = (rendered_page.clone(), social_metadata.clone())
            .join()
            .map(|(rendered, social): &(RenderedPage, social::Metadata)| {
                rss::Input {
                    page: rendered.page.clone(),
                    references: rendered.html.autorefs.clone(),
                    card: social.card.clone(),
                }
            });
        let rss_artifacts = rss::Rss::new(&self.config).setup(
            &rss_documents,
            &autorefs,
            &configuration,
        );
        let llmstxt_documents =
            rendered_page.filter_map(|rendered: &RenderedPage| {
                rendered
                    .html
                    .llmstxt
                    .as_ref()
                    .map(|content| llmstxt::Input {
                        page: rendered.page.clone(),
                        content: content.clone(),
                        references: rendered.html.autorefs.clone(),
                    })
            });
        let llmstxt_artifacts = plugins.llmstxt.setup(
            &llmstxt_documents,
            &autorefs,
            &sources_ready,
            self.strict,
        );
        let notebook_artifacts = notebook_sources(&self.config, &markdown);
        let extra_artifacts =
            (rss_artifacts, llmstxt_artifacts, notebook_artifacts).coalesce();
        let template_assets = render_templates(
            &self.config,
            self.strict,
            &files,
            &page,
            &nav,
            &assets,
            &minify,
            &privacy,
        );
        let (unresolved, page_assets) = render_pages(
            &self.config,
            &site_page,
            &social_metadata,
            &nav,
            &autorefs,
            &assets,
            &minify,
            &mkdocstrings,
            &extra_artifacts,
            &privacy,
            &plugins.meta_descriptions,
            &sources_ready,
            self.strict,
        );
        privacy
            .setup(&(resource_assets, template_assets, page_assets).coalesce());
        validate(
            &self.config,
            self.strict,
            &files,
            &inputs,
            &page,
            &unresolved,
        );
    }
}

// ----------------------------------------------------------------------------
// Functions
// ----------------------------------------------------------------------------

/// Applies revision-complete blog view variables to their containing pages.
fn apply_blog(
    pages: &Stream<Id, RenderedPage>, patches: &Stream<Id, blog::Patch>,
) -> Stream<Id, RenderedPage> {
    (pages.clone(), patches.clone()).left_join().map(
        |(rendered, patch): &(RenderedPage, Option<blog::Patch>)| {
            let mut rendered = rendered.clone();
            if let Some(patch) = patch {
                if let Some(url) = &patch.navigation_url {
                    rendered.page.apply_navigation_url(url.clone());
                }
                if let Some((previous, next)) = &patch.siblings {
                    rendered.page.apply_navigation_siblings(
                        previous.clone(),
                        next.clone(),
                    );
                }
                if let Some(template) = &patch.template {
                    rendered.page.apply_default_template(template.clone());
                }
                if patch.content.is_some() || patch.toc.is_some() {
                    rendered.page.apply_derived(
                        patch.content.clone(),
                        patch.toc.clone(),
                        BTreeMap::new(),
                    );
                }
                rendered.page.merge_properties(&patch.properties);
                rendered
                    .page
                    .merge_template_variables(patch.variables.clone());
            }
            rendered
        },
    )
}

/// Resolve source-file links after all pages have their published routes.
fn apply_routed_links(
    config: &Config, pages: &Stream<Id, RenderedPage>,
    routed: &Stream<Id, PageDescriptor>,
) -> Stream<Id, RenderedPage> {
    let config = config.clone();
    let notebooks = config
        .project
        .plugins
        .jupyter
        .as_ref()
        .is_some_and(JupyterPlugin::is_enabled);
    let relocations = routed.filter_map(move |descriptor: &PageDescriptor| {
        if !matches!(&descriptor.origin, PageOrigin::Source(_)) {
            return Ok(None);
        }
        let ordinary = PageRoute::from_source(
            &config,
            descriptor.document.source.clone(),
        )?
        .url;
        let published = descriptor.route.url.clone();
        let mut sources = Vec::new();
        if ordinary != published {
            sources.push(ordinary);
        }
        // Raw source URLs from notebooks are resolved only for admitted pages.
        // Ignored notebooks and scripts are retained as downloadable assets.
        if notebooks {
            sources.push(
                Uri::from(descriptor.document.source.as_str()).to_string(),
            );
        }
        let decoded = sources
            .iter()
            .map(|source| {
                percent_decode_str(source).decode_utf8_lossy().into_owned()
            })
            .collect();
        Ok::<_, PathError>((!sources.is_empty()).then_some(RoutedLink {
            sources,
            decoded,
            published,
        }))
    });
    let selected = relocations.select(pages, |rendered| {
        let targets =
            html::local_targets(&rendered.page.content, &rendered.page.url);
        move |route: &RoutedLink| {
            route
                .sources
                .iter()
                .chain(&route.decoded)
                .any(|source| targets.contains(source))
        }
    });
    (pages.clone(), selected).join().map(
        |(rendered, routes): &(RenderedPage, Vec<(Key<Id>, RoutedLink)>)| {
            let mut rendered = rendered.clone();
            let mut mappings = HashMap::new();
            for (_, route) in routes {
                for source in &route.decoded {
                    mappings
                        .entry(source.clone())
                        .or_insert_with(|| route.published.clone());
                }
            }
            for (_, route) in routes {
                for source in &route.sources {
                    mappings.insert(source.clone(), route.published.clone());
                }
            }
            if let Some(content) = html::rewrite_urls(
                &rendered.page.content,
                &rendered.page.url,
                &mappings,
            ) {
                rendered.page.apply_derived(
                    Some(content),
                    None,
                    BTreeMap::new(),
                );
            }
            rendered
        },
    )
}

fn resolve_navigation(
    config: &Config, strict: bool, blogs: &blog::Blog,
    sources: &Stream<Id, Source>, navigation_pages: &Stream<Id, Page>,
    all_pages: &Stream<Id, Page>, view_pages: &Stream<Id, blog::ViewPageSpec>,
) -> Signal<Id, NavigationResolution> {
    let awesome_nav = awesome_nav::AwesomeNav::new(config, strict)
        .expect("awesome-nav configuration is validated during loading");
    let resolution = if awesome_nav.is_enabled() {
        awesome_nav.setup(awesome_nav::Dependencies {
            sources,
            pages: navigation_pages,
            all_pages,
        })
    } else {
        literate_nav::LiterateNav::new(config).setup(
            literate_nav::Dependencies {
                sources,
                pages: navigation_pages,
                all_pages,
            },
        )
    };
    let resolution = blogs.navigation(&resolution, all_pages, view_pages);
    nav_weight::NavWeight::new(config, strict).setup(&resolution)
}

/// Retains the lightweight autorefs facts needed for ordinary link resolution.
fn autorefs_page_input(rendered: &RenderedPage) -> autorefs::PageInput {
    autorefs::PageInput {
        source: rendered.page.source().clone(),
        facts: rendered.html.autorefs_registrations.clone(),
    }
}

/// Retains resolved page data when backlink collection is enabled.
fn autorefs_backlink_input(rendered: &RenderedPage) -> autorefs::BacklinkInput {
    autorefs::BacklinkInput {
        page: rendered.page.clone(),
        facts: rendered.html.autorefs_registrations.clone(),
        references: rendered.html.autorefs.clone(),
    }
}

// ----------------------------------------------------------------------------

/// Applies the homepage flag and explicit titles from resolved navigation.
fn apply_navigation(
    pages: &Stream<Id, RenderedPage>,
    resolution: &Signal<Id, NavigationResolution>,
) -> Stream<Id, RenderedPage> {
    pages.product(resolution).map(
        |rendered: &RenderedPage, resolution: &NavigationResolution| {
            let mut rendered = rendered.clone();
            let homepage = resolution.navigation.homepage.as_ref();
            rendered.page.is_homepage = homepage.is_some_and(|item| {
                item.url.as_deref() == Some(&rendered.page.url)
            });
            if let Some(title) = resolution.title(rendered.page.source()) {
                rendered.page.apply_navigation_title(title);
            }
            rendered
        },
    )
}

/// Create a stream to collect references from all Markdown files.
fn collect_references(
    config: &Config, files: &Stream<Id, Input>,
) -> Stream<Id, SharedReferences> {
    let matcher = Arc::new(
        Matcher::from_str(&format!(
            "zrs::::{}:**/*.md:",
            config.project.docs_dir
        ))
        .expect("invariant"),
    );

    // Create pipeline to collect references
    files
        .filter(move |id: &Id| matcher.is_match(id).expect("invariant"))
        .map(|source: &Input| {
            let references: References =
                source.source.read_to_string()?.parse()?;
            Ok::<_, anyhow::Error>(SharedReferences::from(references))
        })
}

/// Collect the paths of all sources that images may reference.
///
/// Images are not limited to pages, so every file of the documentation is a
/// valid target. Excluded files are retained here, because exclusion only
/// controls what is published, not what a page may reference.
fn collect_source_paths(
    config: &Config, sources: &Stream<Id, Input>,
) -> Signal<Id, SourcePaths> {
    let docs = config.project.docs_dir.clone();
    sources
        .map(move |id: &Id, _: &Input| {
            if id.context() == docs {
                vec![id.location().to_string()]
            } else {
                Vec::new()
            }
        })
        .reduce(|files: &dyn Collection<Key<Id>, Vec<String>>| {
            // The index is broadcast by product, so its allocation must be
            // shared to avoid a full copy for every page.
            Some(SourcePaths(Arc::new(
                files.values().flatten().cloned().collect::<Vec<_>>(),
            )))
        })
}

/// Validate references and autorefs after every current page has rendered.
fn validate(
    config: &Config, strict: bool, files: &Stream<Id, Input>,
    sources: &Stream<Id, Input>, pages: &Stream<Id, Page>,
    unresolved: &Stream<Id, UnresolvedAutorefs>,
) {
    let validation = config.project.validation.clone();
    if !validation.is_enabled() {
        return;
    }

    let references = collect_references(config, files);
    let anchors = pages.map(|page: &Page| {
        page.content.parse::<Anchors>().map_err(anyhow::Error::from)
    });
    let pages = (references, anchors, unresolved.clone()).join();
    let sources = collect_source_paths(config, sources);

    // This reduction is downstream of rendering, so its terminal is reached
    // only after every page in the settled relation produced a result.
    let _ = pages.product(&sources).reduce(
        move |pages: &dyn Collection<
            Key<Id>,
            ((SharedReferences, Anchors, UnresolvedAutorefs), SourcePaths),
        >| {
            // Keep this as a borrowed iterator. Validation only needs the
            // settled relation for the duration of this invocation, so
            // materializing owned tuples would duplicate all anchor and
            // unresolved-autoref data at peak.
            let sources = pages
                .values()
                .next()
                .map(|(_, sources)| sources.0.as_slice())
                .unwrap_or_default();

            let issues = Issues::new(
                pages.iter().map(|(key, (page, _))| (key, page)),
                sources,
                validation.absolute_links_relative_to_docs,
            );
            issues.print(&validation, strict)?;
            Ok::<_, anyhow::Error>(Some(()))
        },
    );
}

/// Compute a hash of the page content relevant to template rendering.
fn page_hash(
    page: &Page, autorefs: &autorefs::References, social: &social::Metadata,
) -> u64 {
    let mut hasher = DefaultHasher::new();
    page.content.hash(&mut hasher);
    page.meta.hash(&mut hasher);
    page.hash_derived_template_context(&mut hasher);
    autorefs.hash(&mut hasher);
    social.hash(&mut hasher);
    hasher.finish()
}

fn setup_blog(
    blogs: &blog::Blog, documents: &Stream<Id, DocumentHeader>,
    sources: &Stream<Id, Source>,
) -> blog::Output {
    blogs.setup(blog::Dependencies { documents, sources })
}

/// Publish notebook source and configured data files beside their pages.
fn notebook_sources(
    config: &Config, pages: &Stream<Id, PageDescriptor>,
) -> Stream<Id, output::Artifact> {
    let config = config.clone();
    pages.flat_map(move |page: &PageDescriptor| {
        if !page.document.notebook {
            return Ok(Vec::new());
        }
        let plugin =
            config.project.plugins.jupyter.as_ref().expect("invariant");
        let name = page.document.source.file_name();
        let destination = page.route.destination.as_str();
        let parent = destination.rsplit_once('/').map(|(parent, _)| parent);
        let mut artifacts = Vec::new();
        let mut add = |name: &str, contents: Vec<u8>| -> anyhow::Result<()> {
            let destination = match parent {
                Some(parent) => format!("{parent}/{name}"),
                None => name.to_owned(),
            }
            .parse::<SitePath>()?;
            let key = Key::from(
                Id::builder()
                    .provider("jupyter")
                    .context(".")
                    .location(destination.as_str())
                    .build()?,
            );
            artifacts.push((
                key,
                output::Artifact::page(
                    page.origin.clone(),
                    destination,
                    contents,
                ),
            ));
            Ok(())
        };
        if matches!(
            plugin.config.get("include_source"),
            Some(Dynamic::Bool(true))
        ) {
            add(
                name,
                fs::read(config.docs_root().join(&page.document.source))?,
            )?;
        }
        if let Some(Dynamic::Map(data_files)) = plugin.config.get("data_files")
            && let Some(Dynamic::List(files)) =
                data_files.get(page.document.source.as_str())
        {
            for file in files {
                let Dynamic::String(file) = file else {
                    continue;
                };
                let relative = file.trim_start_matches("./");
                let path = relative.parse::<SourcePath>()?;
                add(
                    path.as_str(),
                    fs::read(config.project.root_dir.join(file))?,
                )?;
            }
        }
        Ok::<_, anyhow::Error>(artifacts)
    })
}

/// Read Markdown sources and resolve their pre-render document facts.
fn read_documents(
    config: &Config, files: &Stream<Id, Input>,
) -> Stream<Id, DocumentHeader> {
    let matcher = Arc::new(
        Matcher::from_str(&format!(
            "zrs::::{}:**/*.md:",
            config.project.docs_dir
        ))
        .expect("invariant"),
    );
    let api = config.api.clone();
    let notebooks = config.project.plugins.jupyter.clone();
    let docs_root = config.docs_root().clone();
    let docs_dir = config.project.docs_dir.clone();
    files.filter_map(move |id: &Id, input: &Input| {
        if id.context() != docs_dir {
            return Ok(None);
        }
        let source = id.location().parse::<SourcePath>()?;
        if api.is_control(&id.location()) {
            return Ok(None);
        }
        let markdown = matcher.is_match(id).expect("invariant");
        if !markdown && !matches!(source.extension(), Some("ipynb" | "py")) {
            return Ok(None);
        }
        let notebook = match &notebooks {
            Some(plugin) if !input.source.is_generated() => {
                jupyter::matches(plugin, &docs_root.join(&source))?
            }
            _ => false,
        };
        if !markdown && !notebook {
            return Ok(None);
        }
        let data = input.source.read_to_string()?;
        let (body, page_meta) = if notebook {
            let page_meta =
                jupyter::front_matter(&source, &docs_root.join(&source))?;
            (data, page_meta)
        } else {
            meta::front_matter(&source, &data)?
        };
        let resolved = input.metadata.resolve(&source, page_meta)?;
        let document = if notebook {
            DocumentHeader::notebook(source, body, resolved.values())
        } else {
            DocumentHeader::new(source, body, resolved.values())
        };
        Ok::<_, anyhow::Error>(Some(document))
    })
}

/// Create a stream to process routed Markdown files.
fn process_markdown(
    config: &Config, plugins: &plugin::Settings,
    routed: &Stream<Id, PageDescriptor>,
) -> Stream<Id, RenderedMarkdown> {
    // Create pipeline to render Markdown files
    let plugins = plugins.clone();
    let config = config.clone();
    routed
        // Render Markdown if we don't have a recent cached version at our own
        // disposal. Otherwise, just return that if the content did not change.
        // Note that we need to limit concurrency here, or we'll overwhelm the
        // Python interpreter with all tasks competing for the GIL.
        .map(concurrent(1, move |routed: &PageDescriptor| {
            let origin = routed.origin.clone();
            let route = routed.route.clone();
            let document = routed.document.clone();
            let properties = routed.properties.clone();
            let variables = routed.variables.clone();
            // Pages with Snippets markers or include tags are rendered without
            // caching until their file dependencies are tracked.
            if config.has_snippets(&document.body) || document.notebook {
                render_markdown(
                    &config,
                    origin,
                    route,
                    document,
                    properties,
                    variables,
                    plugins.clone(),
                )
            } else {
                cached(
                    &config,
                    document.source.as_str(),
                    (
                        21_u8,
                        config.hash,
                        origin,
                        document.clone(),
                        route.clone(),
                        properties,
                        variables,
                    ),
                    |(_, _, origin, document, route, properties, variables)| {
                        render_markdown(
                            &config,
                            origin,
                            route,
                            document,
                            properties,
                            variables,
                            plugins.clone(),
                        )
                    },
                )
            }
        }))
}

/// Applies revision-complete tag listings and page-level tag references.
fn apply_tags(
    pipeline: &tags::Tags, pages: &Stream<Id, RenderedPage>,
) -> Stream<Id, RenderedPage> {
    if pipeline.is_empty() {
        return pages.clone();
    }

    let inputs = pages.map(|rendered: &RenderedPage| tags::PageInput {
        page: rendered.page.clone(),
        facts: rendered.html.tags.clone(),
    });
    let patches = pipeline.setup(tags::Dependencies { pages: &inputs });
    (pages.clone(), patches).join().map(
        |(rendered, patch): &(RenderedPage, tags::Patch)| {
            let mut rendered = rendered.clone();
            let variables = patch
                .variables
                .iter()
                .map(|(name, value)| {
                    Ok((name.clone(), Dynamic::from_serialize(value)?))
                })
                .collect::<Result<BTreeMap<_, _>, serde_json::Error>>()?;
            rendered.page.apply_derived(
                patch.content.clone(),
                patch.toc.clone(),
                variables,
            );
            if let Some(search) = &patch.search {
                rendered.html.search = search.clone();
            }
            Ok::<_, serde_json::Error>(rendered)
        },
    )
}

/// Render Markdown and collect the page-local facts produced alongside it.
fn render_markdown(
    config: &Config, origin: PageOrigin, route: PageRoute,
    document: DocumentHeader, properties: BTreeMap<String, Dynamic>,
    variables: BTreeMap<String, Dynamic>, plugins: plugin::Settings,
) -> anyhow::Result<RenderedMarkdown> {
    let mut properties = properties;
    let notebook = document.notebook;
    // Explicit titles are available before rendering unless nav is replaced.
    let navigation_title = if config.project.plugins.awesome_nav.config.enabled
        || config.project.plugins.literate_nav.config.enabled
        || config.project.plugins.autoapi.config.enabled
    {
        None
    } else {
        Navigation::configured_title(&config.project.nav, &document.source)
    };
    let (mut markdown, title) = if notebook {
        let plugin =
            config.project.plugins.jupyter.as_ref().expect("invariant");
        let (markdown, title) = jupyter::render(
            plugin,
            &config.docs_root().join(&document.source),
            &document.source,
            &route.url,
            document.meta,
            &document.title,
            navigation_title,
        )?;
        let title = title.unwrap_or_else(|| document.title.clone());
        if matches!(
            plugin.config.get("include_source"),
            Some(Dynamic::Bool(true))
        ) {
            let name = document.source.file_name();
            let parent = route
                .destination
                .as_str()
                .rsplit_once('/')
                .map(|(parent, _)| parent);
            let path = match parent {
                Some(parent) => format!("{parent}/{name}"),
                None => name.to_owned(),
            };
            let base = config.get_base_path();
            let base = base.trim_end_matches('/');
            let path = Uri::from_parts(path.as_str(), "");
            let url = format!("{base}/{path}");
            properties.insert("nb_url".into(), Dynamic::String(url));
        }
        (markdown, title)
    } else {
        Markdown::new(
            &document.source,
            route.url.clone(),
            document.body,
            document.meta,
            document.title,
            navigation_title.map(str::to_owned),
        )?
    };
    let navigation_title = navigation_title.map(|_| title.clone());
    if let Some(content) = git_authors::replace(&markdown.content, &variables) {
        markdown.replace_content(content);
    }
    let site_markdown = config
        .project
        .plugins
        .jupyter
        .as_ref()
        .is_some_and(JupyterPlugin::uses_site_markdown);
    let source_url = if notebook && !site_markdown {
        // nbconvert URLs are relative to the source file's directory.
        Uri::from_parts(document.source.as_str(), "").to_string()
    } else {
        PageRoute::from_source(config, document.source.clone())?.url
    };
    let mut links = Links::new(
        document.source.as_str(),
        config.project.use_directory_urls,
        &source_url,
        &route.url,
        config.project.validation.absolute_links_relative_to_docs,
    );
    if notebook && !site_markdown {
        links = links.with_source_relative_urls();
    }
    let content = html::scan(&markdown.content, &mut [&mut links]);
    if let Some(content) = content {
        markdown.replace_content(content);
    }
    let html =
        plugin::prepare(&mut markdown, &route.source, &route.url, &plugins)?;
    plugins.blog.apply_readtime(
        &route.source,
        &markdown.content,
        &mut properties,
    )?;
    Ok(RenderedMarkdown {
        origin,
        route,
        properties,
        variables,
        markdown,
        title,
        navigation_title,
        html,
    })
}

/// Generate pages from Markdown files.
fn generate_page(
    config: &Config, markdown: &Stream<Id, RenderedMarkdown>,
) -> Stream<Id, RenderedPage> {
    let config = config.clone();
    markdown.map(move |markdown: &RenderedMarkdown| {
        let mut page = match &markdown.origin {
            PageOrigin::Source(_) => Page::new(
                &config,
                markdown.route.clone(),
                markdown.markdown.clone(),
                markdown.title.clone(),
            ),
            PageOrigin::Generated { identity, provenance } => Page::generated(
                &config,
                identity.clone(),
                provenance.clone(),
                markdown.route.clone(),
                markdown.markdown.clone(),
                markdown.title.clone(),
            ),
        };
        let mut properties = markdown.properties.clone();
        page.set_rendered_navigation_title(markdown.navigation_title.clone());
        if markdown.html.llmstxt.is_some() {
            properties.insert(
                "markdown_url".into(),
                Dynamic::String(llmstxt::markdown_url(page.destination())?),
            );
        }
        page.apply_template_context(properties, markdown.variables.clone());
        Ok::<_, anyhow::Error>(RenderedPage {
            page,
            html: markdown.html.clone(),
        })
    })
}

/// Missing extra templates are reported after the unfiltered source scan.
fn validate_extra_templates(
    config: &Config, strict: bool, ready: &Stream<Id, SourcesReady>,
    files: &Stream<Id, Input>,
) {
    let docs_dir = config.project.docs_dir.clone();

    // Excluded files are retained here so existing templates are not reported
    // as missing. Empty sites and incremental source changes are also checked.
    let seed = ready.map(|_: &SourcesReady| Vec::<String>::new());
    let docs = docs_dir.clone();
    let paths = files.map(move |id: &Id, _: &Input| {
        if id.context() == docs {
            vec![id.location().to_string()]
        } else {
            Vec::new()
        }
    });
    let present = (seed, paths).coalesce().reduce(
        |files: &dyn Collection<Key<Id>, Vec<String>>| {
            Some(files.values().flatten().cloned().collect::<Vec<_>>())
        },
    );
    let configured = config.project.extra_templates.clone();
    let _ = ready.product(&present).map(move |_: &SourcesReady, present: &Vec<String>| {
        let mut missing = false;
        for name in &configured {
            if !present.contains(name) {
                eprintln!("WARNING -  Template skipped: '{name}' not found in docs_dir.");
                missing = true;
            }
        }
        anyhow::ensure!(!strict || !missing, "Aborted because --strict flag is set");
        Ok::<_, anyhow::Error>(())
    });
}

/// Static and extra templates are rendered.
#[allow(clippy::too_many_arguments)]
fn render_templates(
    config: &Config, strict: bool, files: &Stream<Id, Input>,
    pages: &Stream<Id, Page>, nav: &Signal<Id, Navigation>,
    assets: &Stream<Id, minify::Manifest>, minify: &minify::Minify,
    privacy: &privacy::Privacy,
) -> Stream<Id, privacy::Assets> {
    let docs_dir = config.project.docs_dir.clone();

    // Retrieve template names
    let static_templates = &config.project.theme.static_templates.join(",");
    let extra_templates = &config.project.extra_templates.join(",");

    // Build matcher for static and extra templates - we just handle them the
    // same. In MkDocs, extra templates can do even less than static templates,
    // not having access to the `url_filter`, but there's no need for us to
    // differentiate here.
    let mut builder = Matcher::builder();
    builder
        .add(&format!("zrs::::templates/*:{{{static_templates}}}:"))
        .expect("invariant");
    builder
        .add(&format!("zrs::::{docs_dir}:{{{extra_templates}}}:"))
        .expect("invariant");

    // Create matcher from builder, and filter templates
    let matcher = Arc::new(builder.build().expect("invariant"));
    let templates =
        files.filter(move |id: &Id| matcher.is_match(id).expect("invariant"));

    // Add docs directory to theme templates
    let mut theme_dirs = config.theme_dirs.clone();
    theme_dirs.push(config.docs_root().as_path().to_owned());

    // Collect every published page, including pages absent from navigation.
    let pages = pages.reduce(|pages: &dyn Collection<Key<Id>, Page>| {
        let mut pages = pages.values().cloned().collect::<Vec<_>>();
        pages.sort_by(|left, right| {
            left.url
                .cmp(&right.url)
                .then_with(|| left.source().cmp(right.source()))
        });
        Some(TemplatePages(Arc::new(pages)))
    });

    // Create pipeline to render templates
    let renderer = Template::new(theme_dirs);
    let minify = minify.clone();
    let privacy = privacy.clone();
    let config = config.clone();
    templates.product(nav).product(&pages).product(assets).map(
        move |id: &Id,
              input: &((Input, Navigation), TemplatePages),
              assets: &minify::Manifest| {
            let ((input, nav), pages) = input;
            let extra = id.context() == config.project.docs_dir;
            let output = template_output(id)?;
            let name = output.as_str();

            // Render template and write to disk
            let data = if extra {
                let source = input.source.read_to_string()?;
                match renderer.render_extra(&source, &config, nav, pages.0.as_slice(), &assets.project) {
                    Ok(result) => result?,
                    Err(error) => {
                        // Source assets are copied before extra templates are parsed by MkDocs.
                        // Only compilation failures are downgraded to warnings.
                        config.output_root().write(&output, source.as_bytes())?;
                        eprintln!("WARNING -  Error reading template '{name}': {error}");
                        anyhow::ensure!(!strict, "Aborted because --strict flag is set");
                        return Ok(privacy::Assets::default());
                    }
                }
            } else {
                renderer.render(name, &config, nav, pages.0.as_slice(), &assets.project)?
            };
            let (data, downloads) = if output
                .extension()
                .is_some_and(|extension| extension.eq_ignore_ascii_case("html"))
            {
                privacy.html(data, &output)?
            } else {
                (data, privacy::Assets::default())
            };
            let data = minify.template(name, data);
            config.output_root().write(&output, data.as_bytes())?;
            Ok::<_, anyhow::Error>(downloads)
        },
    )
}

/// A template provider identity is mapped to its MkDocs-compatible output.
fn template_output(id: &Id) -> Result<SitePath, PathError> {
    let source = id.location().parse::<SourcePath>()?;
    // Nested paths are preserved for both theme and extra templates.
    source.as_str().parse()
}

/// Render pages.
#[allow(clippy::too_many_arguments)]
fn render_pages(
    config: &Config, pages: &Stream<Id, SitePage>,
    social: &Stream<Id, social::Metadata>, nav: &Signal<Id, Navigation>,
    autorefs: &Signal<Id, autorefs::Registry>,
    assets: &Stream<Id, minify::Manifest>, minify: &minify::Minify,
    mkdocstrings: &mkdocstrings::Mkdocstrings,
    extra: &Stream<Id, output::Artifact>, privacy: &privacy::Privacy,
    descriptions: &meta_descriptions::MetaDescriptions,
    sources_ready: &Stream<Id, SourcesReady>, strict: bool,
) -> (Stream<Id, UnresolvedAutorefs>, Stream<Id, privacy::Assets>) {
    let pages = (pages.clone(), social.clone())
        .join()
        .product(nav)
        .product(autorefs)
        .product(assets)
        .map(
            |input: &(
                ((SitePage, social::Metadata), Navigation),
                autorefs::Registry,
            ),
             assets: &minify::Manifest| {
                let (((page, social), nav), autorefs) = input;
                PageRender {
                    input: page.clone(),
                    nav: nav.clone(),
                    autorefs: autorefs.clone(),
                    project: assets.project.clone(),
                    asset_hash: assets.hash,
                    social: social.clone(),
                }
            },
        );

    let template = OnceLock::new();
    let theme_dirs = config.theme_dirs.clone();
    let minify = minify.clone();
    let privacy = privacy.clone();
    let output = config.output_root().clone();
    let mkdocstrings = mkdocstrings.clone();
    let config = config.clone();
    let meta_descriptions = descriptions.clone();
    let rendered = pages.map(move |input: &PageRender| {
        let mut page = input.input.page.clone();
        meta_descriptions.check(&page, strict)?;
        if config.inclusion.is_draft(page.source().as_str())? {
            let content = format!(
                "<div class=\"mkdocs-draft-marker zensical-draft-marker\" title=\"This page will not be included in the built site.\">DRAFT</div>{}",
                page.content,
            );
            page.apply_derived(Some(content), None, BTreeMap::new());
        }
        let references = &input.input.autorefs;
        let id = page.url.clone();

        // Cache template rendering independently of autorefs, which are
        // substituted below on every pass. Deriving a cache key for the
        // substitution would require the same resolution scan that the
        // substitution itself performs, so caching it can't pay off.
        let args = (
            config.hash,
            input.nav.hash,
            input.asset_hash,
            page_hash(&page, references, &input.social),
        );
        let rendered =
            cached(&config, ("template", id), args, |(_, _, _, _)| {
                let template =
                    template.get_or_init(|| Template::new(theme_dirs.clone()));
                Ok(page.render_template(
                    template,
                    &config,
                    input.nav.clone(),
                    &input.project,
                )?)
            })?;

        // Resolve template references and backlinks in the shared final pass.
        let (data, unresolved) = plugin::finalize(
            rendered.into(),
            references,
            &input.autorefs,
            &mkdocstrings,
            &page.url,
        )?;
        let data = input.social.inject(data);
        let (data, assets) = privacy.html(data, page.destination())?;
        let data = minify.html(data);
        let description = meta_descriptions.document(
            &page, &data, input.input.meta_description_generated,
        );

        Ok::<_, anyhow::Error>(RenderedSitePage {
            artifact: output::Artifact::page(
                page.origin().clone(),
                page.destination().clone(),
                data.into_bytes(),
            ),
            unresolved,
            assets,
            description,
        })
    });
    let artifacts =
        rendered.map(|rendered: &RenderedSitePage| rendered.artifact.clone());
    let documents = rendered
        .filter_map(|rendered: &RenderedSitePage| rendered.description.clone());
    let csv = descriptions.setup(&documents, sources_ready, strict);
    output::setup(output, &(artifacts, extra.clone(), csv).coalesce());
    (
        rendered.map(|rendered: &RenderedSitePage| rendered.unresolved.clone()),
        rendered.map(|rendered: &RenderedSitePage| rendered.assets.clone()),
    )
}

/// Creates a workflow for the given config.
pub fn create_workflow(
    config: &Config, strict: bool, serve: bool, meta: meta::Meta,
    optimize: optimize::Optimize,
) -> anyhow::Result<Workflow<Id>> {
    let exclude = exclude::Exclude::new(config)?;
    let privacy = privacy::Privacy::new(config, strict, optimize.clone())?;
    let git_revision_dates =
        git_revision_date_localized::GitRevisionDates::new(config, strict)?;
    let git_authors = git_authors::GitAuthors::new(config, strict, serve)?;
    Ok(Workflow::build(|workflow| {
        Main {
            config: config.clone(),
            strict,
            serve,
            meta,
            exclude,
            privacy,
            optimize,
            git_revision_dates,
            git_authors,
        }
        .setup(workflow);
    }))
}

// ----------------------------------------------------------------------------
// Tests
// ----------------------------------------------------------------------------

#[cfg(test)]
mod tests {
    use zrx::id::Id;

    use super::template_output;

    #[test]
    fn template_outputs_use_logical_provider_identity() {
        // Nested Unicode paths are retained for both template providers.
        for context in ["templates/0", "docs"] {
            let id = Id::builder()
                .provider("file")
                .context(context)
                .location("nested/café.html")
                .build()
                .unwrap();

            assert_eq!(
                template_output(&id).unwrap().as_str(),
                "nested/café.html"
            );
        }
    }
}
